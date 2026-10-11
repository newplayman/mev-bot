import datetime as dt, hashlib, json, pathlib, subprocess, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import tools.lb_weekend_observer as obs
import tools.lb_weekend_controller as ctl
SYMS=['AAPL','AMZN','COIN','GOOGL','META','MSFT','NVDA','TSLA']
class FakeHandler(BaseHTTPRequestHandler):
 hits=[]; mode='ok'; marks=[]; prices=[]; books=[]; rpc_count=0
 def log_message(self,*a): pass
 def reply(self,status,data):
  b=json.dumps(data).encode();self.send_response(status);self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_GET(self):
  FakeHandler.hits.append(self.path)
  if FakeHandler.mode=='429':return self.reply(429,{'detail':'rate limited'})
  if self.path.endswith('/rhj/assets'):return self.reply(200,{'assets':[{'tokenSymbol':s,'id':'id-'+s,'currentMultiplier':'NaN' if FakeHandler.mode=='badmultiplier' else '2','priceUnit':'USD','deployments':[{'chainId':4663,'contractAddress':'0x'+s}]} for s in SYMS]})
  sym=self.path.rsplit('/',1)[-1];FakeHandler.prices.append(sym)
  return self.reply(200,{'quotes':[{'bid':'100','ask':'101','currency':'USD','isTradingHalt':FakeHandler.mode=='halt','tokenSymbol':'GME' if FakeHandler.mode=='wrongsymbol' else sym,'generatedAt':(dt.datetime.now(dt.timezone.utc)+dt.timedelta(seconds=30 if FakeHandler.mode=='future' else -40 if FakeHandler.mode=='stale' else 0)).isoformat(),'bid':'NaN' if FakeHandler.mode=='badprice' else '100'}]})
 def do_POST(self):
  n=int(self.headers.get('Content-Length',0));body=json.loads(self.rfile.read(n));FakeHandler.hits.append((self.path,body))
  if self.path=='/rpc':
   if FakeHandler.mode=='429':return self.reply(429,{'detail':'rate limited'})
   if FakeHandler.mode=='revert' and body.get('method')=='eth_call':return self.reply(200,{'jsonrpc':'2.0','id':body.get('id'),'error':{'code':-32000,'message':'execution reverted'}})
   result='0x'+''.join(x.to_bytes(32,'big').hex() for x in ((1<<96),0,1,1,1,0,1)) if body.get('method')=='eth_call' else ('0x1' if FakeHandler.mode=='wrongchain' else '0x1237')
   return self.reply(200,{'jsonrpc':'2.0','id':body.get('id'),'result':result})
  if FakeHandler.mode=='429':return self.reply(429,{'detail':'rate limited'})
  typ=body.get('type')
  if typ=='metaAndAssetCtxs':return self.reply(200,[{'universe':[{'name':'xyz:'+s} for s in SYMS]},[{'dayNtlVlm':str(100-i),'markPx':'100.25'} for i,s in enumerate(SYMS)]])
  if typ=='allMids':return self.reply(200,{'xyz:'+s:'100.1' for s in SYMS})
  if typ=='l2Book':
   coin=body['coin'];FakeHandler.books.append(coin);answer='xyz:WRONG' if FakeHandler.mode=='wrongcoin' else coin;levels=[[{'px':'102' if FakeHandler.mode=='crossed' else '99','sz':'4'}],[{'px':'101','sz':'5'}]];return self.reply(200,{'coin':answer,'time':int(time.time()*1000),'levels':levels})
  return self.reply(200,{})
class ObserverTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.server=ThreadingHTTPServer(('127.0.0.1',0),FakeHandler);cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start();cls.base=f'http://127.0.0.1:{cls.server.server_port}'
 @classmethod
 def tearDownClass(cls):cls.server.shutdown();cls.thread.join();cls.server.server_close()
 def setUp(self):FakeHandler.hits=[];FakeHandler.mode='ok';FakeHandler.prices=[];FakeHandler.books=[]
 def test_multiplier_basis_and_symmetric_edge_invariant(self):
  stamp=dt.datetime.now(dt.timezone.utc).isoformat();q={'raw':{'symbol':'AAPL','bid':'100','ask':'101','currency':'USD','generatedAt':stamp},'recv_utc':stamp,'roundtrip_ns':4,'http_status':200}
  one=obs.normalize_rh('AAPL',q,{'currentMultiplier':'1'});two=obs.normalize_rh('AAPL',q,{'currentMultiplier':'NaN' if FakeHandler.mode=='badmultiplier' else '2'})
  self.assertEqual(one['bid_share_usd'],two['bid_share_usd']);self.assertEqual(two['bid_token_usd'],2*one['bid_token_usd'])
  e1=(one['bid_share_usd']/101-1)*10000;e2=(two['bid_share_usd']/101-1)*10000;self.assertEqual(e1,e2)
  self.assertEqual(obs.normalize_rh('AAPL',{'raw':{'symbol':'AAPL','bid':'10','ask':'12','currency':'USD'}},{'currentMultiplier':'NaN' if FakeHandler.mode=='badmultiplier' else '2'})['bid_normalized'],20.0)
 def test_bad_identity_age_prices_halt_cross_and_future_never_valid(self):
  now=dt.datetime.now(dt.timezone.utc);future=(now+dt.timedelta(seconds=4)).isoformat();old=(now-dt.timedelta(seconds=40)).isoformat();recv=now.isoformat();book=[[{'px':'99','sz':'1'}],[{'px':'101','sz':'1'}]]
  self.assertFalse(obs.valid_book('xyz:NVDA','xyz:AAPL',recv,recv,*book,15000));self.assertFalse(obs.valid_book('xyz:AAPL','xyz:AAPL',old,recv,*book,15000));self.assertFalse(obs.valid_book('xyz:AAPL','xyz:AAPL',future,recv,*book,15000));self.assertFalse(obs.valid_book('xyz:AAPL','xyz:AAPL',recv,recv,[{'px':'NaN','sz':'1'}],[{'px':'101','sz':'1'}],15000));self.assertFalse(obs.valid_book('xyz:AAPL','xyz:AAPL',recv,recv,[{'px':'102','sz':'1'}],[{'px':'101','sz':'1'}],15000))
  n=obs.normalize_rh('AAPL',{'raw':{'symbol':'GME','bid':'1','ask':'2','isTradingHalt':True}},{});self.assertFalse(n['mapping_valid']);self.assertEqual(n['bid_raw'],obs.UNKNOWN);self.assertTrue(n['isTradingHalt'])
  self.assertFalse(obs.quote_fresh(-1,15000));self.assertFalse(obs.quote_fresh(float('inf'),15000));self.assertEqual(obs.depth_slippage([{'px':'NaN','sz':'1'}],'bids',10)['slippage_bps'],obs.UNKNOWN)
 def test_dynamic_assessment_degenerate_stop_and_pass(self):
  base={'weekend':'w','fri_close':100,'mon_open':101,'net_edge':5,'roundtrip_cost':1,'predicted_direction':'up','actual_direction':'down'}
  self.assertEqual(obs.assess_window([base]*15)['state'],'DEGENERATE')
  six=[]
  for i in range(6):
   for _ in range(3):six.append({**base,'weekend':f'w{i}'})
  self.assertEqual(obs.assess_window(six)['state'],'PASS')
  stop=[{**r,'net_edge':0,'predicted_direction':'down'} for r in six]
  self.assertEqual(obs.assess_window(stop)['state'],'STOP');self.assertEqual(obs.assess_window(stop[:12])['state'],'STOP');self.assertEqual(obs.assess_window(stop[:9])['state'],'DEGENERATE')
 def test_slot0_word_chain_price_direction_and_reject_padding(self):
  word='0x'+''.join(x.to_bytes(32,'big').hex() for x in ((1<<96),0,1,1,1,0,1));r={'asset':'0xasset','live_token0':'0xquote','live_token1':'0xasset','decimals0':6,'decimals1':18}
  self.assertAlmostEqual(obs.pool_quote_per_token(r,word),1e12)
  with self.assertRaises(ValueError):obs.decode_slot0('0x'+''.join(x.to_bytes(32,'big').hex() for x in ((1<<200)+1,0,1,1,1,0,1)))
  with self.assertRaises(ValueError):obs.decode_slot0('0x'+'00'*32)
  six='0x'+''.join(x.to_bytes(32,'big').hex() for x in ((1<<96),7,1,2,3,4));self.assertEqual(obs.decode_slot0_layout(six)['layout'],'candidate_6_word_slot0');self.assertEqual(obs.decode_slot0_layout(six)['tick'],7)
  with self.assertRaises(ValueError):obs.decode_slot0('0x'+'01'*31)
 def test_noncanonical_tick_extension_is_rejected(self):
  for tick in (((1<<256)-(1<<24)+7),(1<<24)-7):
   word='0x'+''.join(x.to_bytes(32,'big').hex() for x in ((1<<96),tick,1,2,3,4))
   with self.assertRaises(ValueError):obs.decode_slot0_layout(word)
 def test_fake_http_production_entry_8_assets_raw_mark_mid_pool_slots(self):
  with tempfile.TemporaryDirectory() as td,patch.object(obs,'RH',self.base),patch.object(obs,'HL',self.base+'/info'),patch.object(obs.time,'sleep',lambda _:None):
   routes={'rpc_url':self.base+'/rpc','chain_id':4663,'routes':[{'symbol':s,'pool':'0xpool'+s,'asset':'0x'+s,'live_token0':'0xquote','live_token1':'0x'+s,'decimals0':6,'decimals1':18,'quote':'USDG','quote_address':'0xquote','live_token0':'0xquote','live_token1':'0x'+s,'expected_token0':'0xquote','expected_token1':'0x'+s,'registry_venue':'uniswap_v3','verified':True,'checks':{k:True for k in ('code_nonempty','token0_match','token1_match','fee_match','liquidity_positive','slot0_decoded')}} for s in SYMS]}
   rp=pathlib.Path(td,'routes.json');rp.write_text(json.dumps(routes));o=obs.Observer(td,15,1,routes_file=rp,max_symbols=8);self.assertEqual(o.run(),1)
   rows=[json.loads(x) for x in pathlib.Path(td,'normalized.jsonl').read_text().splitlines()];quotes=[x for x in rows if x.get('kind')=='rh_quote'];books=[x for x in rows if x.get('kind')=='hl_executable_quote'];pools=[x for x in rows if x.get('kind')=='pool_slot0'];marks=[x for x in rows if x.get('kind')=='hl_xyz_mark'];mids=[x for x in rows if x.get('kind')=='hl_xyz_mid']
   self.assertEqual(len(quotes),8);self.assertEqual(len(books),8);self.assertEqual(len(pools),8);self.assertEqual(len(marks),8);self.assertEqual(len(mids),8)
   self.assertEqual({s:sum(q['symbol']==s for q in quotes) for s in SYMS},{s:1 for s in SYMS});self.assertEqual({s:sum(q['symbol']==s for q in pools) for s in SYMS},{s:1 for s in SYMS})
   self.assertEqual(len(list(pathlib.Path(td,'raw').glob('*.jsonl'))),3);self.assertEqual(len(hashlib.sha256(pathlib.Path(td,'normalized.jsonl').read_bytes()).hexdigest()),64)
   for q in quotes:self.assertEqual(q['bid_share_usd'],100);self.assertEqual(q['bid_token_usd'],200)
   for x in books:self.assertAlmostEqual(x['pool_quote_per_share'],5e11);self.assertEqual(x['mark'],'100.25');self.assertEqual(x['mid'],'100.1');self.assertEqual(x['net_edge'],obs.UNKNOWN)
   for x in pools:self.assertEqual(x['status'],'OK');self.assertEqual(x['chain_id'],'0x1237');self.assertTrue(x['raw_response']['result'].startswith('0x'))
   ledger=[json.loads(x) for x in pathlib.Path(td,'request_ledger.jsonl').read_text().splitlines()];self.assertTrue(all('monotonic_ns'in x and 'http_status'in x and 'roundtrip_ns'in x and 'request_json'in x for x in ledger))
 def test_fake_http_six_assets_three_cycles_real_fifteen_second_clock(self):
  with tempfile.TemporaryDirectory() as td,patch.object(obs,'RH',self.base),patch.object(obs,'HL',self.base+'/info'):
   routes={'rpc_url':self.base+'/rpc','chain_id':4663,'routes':[{'symbol':s,'pool':'0xpool'+s,'asset':'0x'+s,'live_token0':'0xquote','live_token1':'0x'+s,'decimals0':6,'decimals1':18,'quote':'USDG','quote_address':'0xquote','expected_token0':'0xquote','expected_token1':'0x'+s,'checks':{k:True for k in ('code_nonempty','token0_match','token1_match','fee_match','liquidity_positive','slot0_decoded')}} for s in SYMS]}
   rp=pathlib.Path(td,'routes.json');rp.write_text(json.dumps(routes));o=obs.Observer(td,15,3,routes_file=rp,max_symbols=6);self.assertEqual(o.run(),3)
   rows=[json.loads(x) for x in pathlib.Path(td,'normalized.jsonl').read_text().splitlines()];quotes=[x for x in rows if x.get('kind')=='rh_quote']
   self.assertEqual(len(quotes),18)
   for sym in SYMS[:6]:
    actual=[x['actual_symbol_interval_seconds'] for x in quotes if x['symbol']==sym and x['actual_symbol_interval_seconds']!=obs.UNKNOWN]
    self.assertEqual(len(actual),2);self.assertTrue(all(15.0<=v<=20.0 for v in actual),actual)
   batches=[x for x in rows if x.get('kind')=='batch_timing'];self.assertEqual(len(batches),3);self.assertTrue(all(x['overrun_seconds']==max(0,x['elapsed_ns']/1e9-15) for x in batches),[x['overrun_seconds'] for x in batches])
   summary={'assets':6,'cycles':3,'target_interval_seconds':15,'allowed_actual_interval_seconds':[15,20],'per_symbol_actual_intervals':{sym:[x['actual_symbol_interval_seconds'] for x in quotes if x['symbol']==sym and x['actual_symbol_interval_seconds']!=obs.UNKNOWN] for sym in SYMS[:6]},'batch_elapsed_seconds':[x['elapsed_ns']/1e9 for x in batches],'batch_overrun_seconds':[x['overrun_seconds'] for x in batches]}
   pathlib.Path('out/lb/high-20261011/timing_summary.json').write_text(json.dumps(summary,indent=2)+'\n')
 def test_frozen_real_slot0_6_and_7_word_raw_through_price_function(self):
  checked=0;priced=0;unbound=[]
  for file in (pathlib.Path('out/lb/preflight/rpc_raw.jsonl'),pathlib.Path('out/lb/preflight_depth/rpc_raw.jsonl')):
   for line in file.read_text().splitlines():
    row=json.loads(line); raw=row.get('raw',{}); result=raw.get('result',''); n=(len(result)-2)//64 if result.startswith('0x') else 0
    if n not in (6,7): continue
    decoded=obs.decode_slot0_layout(result); route=next((r for r in json.loads(pathlib.Path('out/lb/preflight/routes.json').read_text())['routes']+json.loads(pathlib.Path('out/lb/preflight_depth/routes.json').read_text())['routes'] if r['pool'].lower()==row.get('params',[{}])[0].get('to','').lower()),None)
    self.assertEqual(decoded['word_count'],n); self.assertTrue(obs.finite_positive(decoded['sqrtPriceX96'])); checked+=1
    if route:
     price=obs.pool_quote_per_token(route,result); self.assertTrue(obs.finite_positive(price)); priced+=1
    else: unbound.append(row.get('params',[{}])[0].get('to'))
  self.assertEqual(checked,16);self.assertEqual(priced,12);self.assertEqual(len(unbound),4)
 def test_rpc_wrong_chain_and_429_fail_closed(self):
  route={'symbol':'AAPL','pool':'0xpool','asset':'0xAAPL','live_token0':'0xquote','live_token1':'0xAAPL','expected_token0':'0xquote','expected_token1':'0xAAPL','quote':'USDG','decimals0':6,'decimals1':18}
  with tempfile.TemporaryDirectory() as td,patch.object(obs.time,'sleep',lambda _:None):
   o=obs.Observer(td);o.rpc_url=self.base+'/rpc';o.routes={'AAPL':route};o.rpc_chain_ok=True;FakeHandler.mode='wrongchain';ch=o.call('rpc',self.base+'/rpc',{'jsonrpc':'2.0','id':1,'method':'eth_chainId','params':[]});o.rpc_chain_ok=ch['raw'].get('result')=='0x1237';x=o.rpc_slot('AAPL');self.assertTrue(x['status'].startswith('UNKNOWN'));self.assertEqual(x['quote_per_token'],obs.UNKNOWN)
   o2=obs.Observer(pathlib.Path(td,'r429'));o2.rpc_url=self.base+'/rpc';o2.routes={'AAPL':route};o2.rpc_chain_ok=True;FakeHandler.mode='429';y=o2.rpc_slot('AAPL');self.assertTrue(o2.stop);self.assertEqual(y['status'],'UNKNOWN');self.assertTrue(pathlib.Path(td,'r429','notify.jsonl').exists())
   o3=obs.Observer(pathlib.Path(td,'revert'));o3.rpc_url=self.base+'/rpc';o3.routes={'AAPL':route};o3.rpc_chain_ok=True;FakeHandler.mode='revert';FakeHandler.hits=[];z=o3.rpc_slot('AAPL');self.assertEqual(z['status'],'UNKNOWN');self.assertEqual(len(FakeHandler.hits),1);self.assertEqual(FakeHandler.hits[0][1]['method'],'eth_call');self.assertEqual(FakeHandler.hits[0][1]['params'][0]['data'],'0x3850c7bd')
 def test_window_end_suppresses_next_request(self):
  with tempfile.TemporaryDirectory() as td,patch.object(obs,'req',side_effect=AssertionError('network must be suppressed')):
   o=obs.Observer(td);o.normal_end=True;x=o.call('rpc','http://127.0.0.1/never');self.assertEqual(x['event'],'SUPPRESSED_WINDOW_END');row=json.loads(pathlib.Path(td,'request_ledger.jsonl').read_text());self.assertIsNone(row['http_status'])
 def test_fake_429_stops_and_notifies_without_following_calls(self):
  with tempfile.TemporaryDirectory() as td,patch.object(obs,'RH',self.base),patch.object(obs,'HL',self.base+'/info'):
   FakeHandler.mode='429';o=obs.Observer(td,10,2);o.setup();self.assertTrue(o.stop);self.assertEqual(FakeHandler.hits,['/rhj/assets']);self.assertTrue(pathlib.Path(td,'notify.jsonl').exists())
 def test_production_cli_wrongcoin_halt_crossed_all_unknown_edges(self):
  for mode in ('wrongcoin','halt','crossed','future','stale','badmultiplier','badprice','wrongsymbol'):
   with self.subTest(mode=mode),tempfile.TemporaryDirectory() as td,patch.object(obs,'RH',self.base),patch.object(obs,'HL',self.base+'/info'),patch.object(obs.time,'sleep',lambda _:None),patch.object(sys,'argv',['lb_weekend_observer.py','--out',td,'--cycles','1','--interval','15','--max-symbols','8','--assets-file',str(pathlib.Path(td,'assets.json')),'--routes-file',str(pathlib.Path(td,'missing.json'))]):
    pathlib.Path(td,'assets.json').write_text(json.dumps({'assets':[{'symbol':sym,'depth_rank':i} for i,sym in enumerate(SYMS,1)]}));FakeHandler.mode=mode;self.assertEqual(obs.main(),2);rows=[json.loads(x) for x in pathlib.Path(td,'normalized.jsonl').read_text().splitlines()];quotes=[x for x in rows if x.get('kind')=='hl_executable_quote'];self.assertEqual(len(quotes),8);self.assertTrue(all(x['gross_edge_rh_bid_vs_hl_ask']==obs.UNKNOWN for x in quotes))
 def test_global_rh_limit_and_symbol_selection(self):
  with tempfile.TemporaryDirectory() as td:
   o=obs.Observer(td,15,0);o.call('rh',self.base+'/one');o.call('rh',self.base+'/two');rows=[json.loads(x) for x in pathlib.Path(td,'request_ledger.jsonl').read_text().splitlines()];self.assertGreaterEqual(rows[1]['start_monotonic_ns']-rows[0]['start_monotonic_ns'],1_000_000_000)
  ranked=[{'symbol':s,'depth_rank':i} for i,s in enumerate(SYMS+['GME'],1)]
  self.assertEqual(len(obs.choose_symbols(ranked)),6);self.assertEqual(len(obs.choose_symbols(ranked,8)),8);self.assertEqual([x['symbol'] for x in obs.choose_symbols(ranked)],SYMS[:6])
 def test_controller_utc_lock_window_and_subprocess_exit_codes(self):
  self.assertEqual(ctl.parse('2026-10-11T23:50:00Z').utcoffset(),dt.timedelta(0));self.assertEqual(ctl.parse_window('2026-10-11T23:50:00Z','2026-10-12T02:00:00Z')[1].hour,2)
  with tempfile.TemporaryDirectory() as td:
   fake=pathlib.Path(td,'fake_observer.py');fake.write_text('raise SystemExit(0)\n')
   start=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(seconds=1)).replace(microsecond=0);end=start+dt.timedelta(seconds=3);out=pathlib.Path(td,'run')
   args=[sys.executable,'tools/lb_weekend_controller.py','--start',start.isoformat(),'--end',end.isoformat(),'--out',str(out),'--observer',str(fake),'--assets-file',str(fake),'--routes-file',str(fake)]
   cp=subprocess.run(args,capture_output=True,text=True,timeout=8);self.assertEqual(cp.returncode,0,cp.stderr);events=[json.loads(x) for x in (out/'controller_events.jsonl').read_text().splitlines()];self.assertIn('CHILD_EXITED',[x['event'] for x in events]);self.assertTrue(events[-1]['child_exited'])
   bad=pathlib.Path(td,'fake_429.py');bad.write_text('raise SystemExit(2)\n');start=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(seconds=1)).replace(microsecond=0);end=start+dt.timedelta(seconds=3);out2=pathlib.Path(td,'run429');cp=subprocess.run([sys.executable,'tools/lb_weekend_controller.py','--start',start.isoformat(),'--end',end.isoformat(),'--out',str(out2),'--observer',str(bad),'--assets-file',str(bad),'--routes-file',str(bad)],capture_output=True,text=True,timeout=8);self.assertEqual(cp.returncode,2);events=[json.loads(x) for x in (out2/'controller_events.jsonl').read_text().splitlines()];self.assertEqual(events[-1]['event'],'FINISHED');self.assertEqual(events[-1]['exit_code'],2)
   sleeper=pathlib.Path(td,'sleep.py');sleeper.write_text('import time;time.sleep(30)\n');start=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(seconds=1)).replace(microsecond=0);end=start+dt.timedelta(seconds=2);out3=pathlib.Path(td,'runend');cp=subprocess.run([sys.executable,'tools/lb_weekend_controller.py','--start',start.isoformat(),'--end',end.isoformat(),'--out',str(out3),'--observer',str(sleeper),'--assets-file',str(sleeper),'--routes-file',str(sleeper)],capture_output=True,text=True,timeout=8);self.assertNotEqual(cp.returncode,0);events=[json.loads(x) for x in (out3/'controller_events.jsonl').read_text().splitlines()];self.assertIn('WINDOW_END_TERMINATED',[x['event'] for x in events]);self.assertTrue(events[-1]['child_exited'])
if __name__=='__main__':unittest.main()
