import importlib.util
import hashlib, json, time
import os, shutil
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

P=Path(__file__).resolve().parents[1]/'tools/onchain_research/gen_gk_wsnet_trigger.py'
spec=importlib.util.spec_from_file_location('gk',P); gk=importlib.util.module_from_spec(spec); spec.loader.exec_module(gk)

def market(borrow='4999999.99'):
 return {'marketId':gk.EXPECTED_MARKET_ID,'chain':{'id':4663,'network':'Robinhood Chain'},'collateralAsset':{'address':gk.EXPECTED_COLLATERAL,'symbol':'wsNET'},'loanAsset':{'address':gk.EXPECTED_LOAN,'symbol':'USDG'},'state':{'borrowAssetsUsd':borrow,'timestamp':int(datetime(2026,10,11,tzinfo=timezone.utc).timestamp())}}
def event(i,ts,amount='1000000000',price='1',lltv='0.625'):
 return {'chain':{'id':4663},'txHash':f'0x{i}','logIndex':0,'timestamp':str(ts),'type':'Liquidation','data':{'__typename':'MarketTransactionLiquidationData','repaidAssets':amount,'liquidator':'0xL'},'market':{'marketId':gk.EXPECTED_MARKET_ID,'lltv':lltv,'loanAsset':{'address':gk.EXPECTED_LOAN,'decimals':6,'price':{'usd':price,'timestamp':ts}}}}

def test_identity_needs_unique_chain_and_assets():
 m=market(); assert gk.market_identity([m]) is m
 try:gk.market_identity([m,m])
 except RuntimeError as e: assert 'NOT_UNIQUE' in str(e)
 else:assert False

def test_borrow_exact_boundary_and_unknown():
 t=datetime(2026,10,11,tzinfo=timezone.utc)
 assert gk.evaluate(market('5000000'),[],t)['trigger_borrow_5000000']
 assert not gk.evaluate(market('4999999.99'),[],t)['trigger_borrow_5000000']
 assert gk.evaluate(market(None),[],t)['borrow_usd']=='UNKNOWN'

def test_gross_reward_boundary_and_missing_amount():
 t=datetime(2026,10,11,tzinfo=timezone.utc); cutoff=int(t.timestamp())-86400
 # 6 decimals, LLTV 62.5%, gross factor 1/0.8875 - 1.
 amount=str(Decimal('3000')/((Decimal(1)/Decimal('0.8875')-1))*Decimal(10)**6)
 e=event(1,int(t.timestamp()),amount)
 assert gk.evaluate(market(),[e],t)['trigger_gross_3000']
 e['data'].pop('repaidAssets')
 assert gk.evaluate(market(),[e],t)['gross_usd_7d']=='UNKNOWN'

def test_rolling_24h_dedup_and_three_trigger():
 t=datetime(2026,10,11,tzinfo=timezone.utc); ts=int(t.timestamp())
 rows=[event(i,ts-3600) for i in range(3)]; rows += [rows[0]]
 v=gk.evaluate(market(),rows,t); assert v['unique_rolling_24h']==3 and v['trigger_24h_count_3']
 assert gk.evaluate(market(),[event(1,ts-86401)],t)['unique_rolling_24h']==0

def test_error_empty_missing_page_expiry_and_manifest_tamper(tmp_path):
 assert gk.tx_rows({'data':{'marketTransactions':{'items':[]}}})==[]
 for status,body,needle in [(429,b'{}','429'),(200,b'','EMPTY'),(200,b'{','INVALID'),(200,b'{"errors":[1]}','GRAPHQL'),(200,b'{}','MISSING_DATA')]:
  try:gk.decode_payload(status,body)
  except RuntimeError as e:assert needle in str(e)
  else:assert False
 assert gk.page_terminal(0,0,0)
 assert not gk.page_terminal(1,10,1)
 for seen,total,count,needle in [(1,None,1,'COUNT_UNKNOWN'),(1,10,0,'EMPTY_PAGE')]:
  try:gk.page_terminal(seen,total,count)
  except RuntimeError as e:assert needle in str(e)
  else:assert False
 assert gk.market_rows({'data':{}})==[]
 gk.save(tmp_path,{'status':'EXPIRED_NO_HTTP'}); assert (tmp_path/'manifest.json').exists()
 # Complete fixtures are accepted only through recorded hashes; byte mutation invalidates the digest.
 fixture=tmp_path/'fixture.json'; fixture.write_text('{"data":{}}'); digest=gk.sha(fixture.read_bytes()); fixture.write_text('{"data": {}}'); assert digest!=gk.sha(fixture.read_bytes())

def test_unknown_inputs_do_not_become_false_or_zero():
 t=datetime(2026,10,11,tzinfo=timezone.utc); e=event(1,int(t.timestamp())); e.pop('timestamp')
 v=gk.evaluate(market(None),[e],t)
 assert v['unique_rolling_24h']=='UNKNOWN' and v['trigger_24h_count_3'] is None and v['trigger'] is None

def test_expiry_inclusive_makes_zero_http_calls(tmp_path,monkeypatch):
 monkeypatch.setattr(sys,'argv',[str(P),'--out',str(tmp_path),'--dry-run','--now',gk.EXPIRY])
 assert gk.main()==0
 result=__import__('json').loads((tmp_path/'result.json').read_text())
 assert result['status']=='EXPIRED_NO_HTTP' and result['requests']==0 and result['http_ledger']==[]

def test_completed_run_idempotent_and_partial_capture_preserved(tmp_path,monkeypatch):
 done=tmp_path/'done'; done.mkdir(); (done/'result.json').write_text('{"status":"COMPLETE"}')
 monkeypatch.setattr(sys,'argv',[str(P),'--out',str(done),'--dry-run'])
 assert gk.main()==0
 partial=tmp_path/'partial'; partial.mkdir(); raw=partial/'001.response.body'; raw.write_bytes(b'original')
 (partial/'request_ledger.jsonl').write_text('{"label":"first","http_status":200}\n')
 monkeypatch.setattr(sys,'argv',[str(P),'--out',str(partial),'--dry-run'])
 assert gk.main()==2
 assert raw.read_bytes()==b'original'
 result=__import__('json').loads((partial/'result.json').read_text())
 assert result['status']=='ERROR_UNKNOWN' and result['error'].endswith('PARTIAL_CAPTURE_EXISTS_USE_NEW_RUN_DIR') and result['requests']==1

def test_gk_uses_the_shared_external_graphql_lock(tmp_path,monkeypatch):
 class Response:
  status=200
  sent=False
  def __enter__(self):return self
  def __exit__(self,*args):return False
  def read(self,n=-1):
   if self.sent:return b''
   self.sent=True;return b'{"data":{}}'
 monkeypatch.setattr(gk,'urlopen',lambda *args,**kwargs:Response())
 c=gk.Collector(tmp_path/'run',tmp_path/'shared',1)
 assert c.post('{x}',{},'probe')=={'data':{}}
 state=json.loads((tmp_path/'research-http-shared-state.json').read_text())
 assert state['last_caller']=='gk_wsnet_trigger' and (tmp_path/'research-http-shared.lock').exists()

def test_unknown_inputs_do_not_become_false_or_zero():
 t=datetime(2026,10,11,tzinfo=timezone.utc); e=event(1,int(t.timestamp())); e.pop('timestamp')
 v=gk.evaluate(market(None),[e],t)
 assert v['unique_rolling_24h']=='UNKNOWN' and v['trigger_24h_count_3'] is None and v['trigger'] is None

def test_actual_http_capture_offline_and_tamper_rejection(tmp_path):
 source=os.environ.get('GK_CAPTURE_DIR')
 if not source: return
 target=tmp_path/'captured'; shutil.copytree(source,target)
 canonicalize_fixture(target)
 assert gk.verify_capture(target)['status']=='VERIFIED_OFFLINE'
 # Re-signing a forged derived value is not authority: replay must rebuild from raw requests and bodies.
 result=json.loads((target/'result.json').read_text()); result['market']['state']['borrowAssetsUsd']=6000000
 result['evaluation']['borrow_usd']='6000000'; result['evaluation']['trigger_borrow_5000000']=True
 (target/'result.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n'); resign_manifest(target)
 try:gk.verify_capture(target)
 except ValueError as e:assert 'DERIVED_RESULT' in str(e)
 else:assert False
 # Restored copy: mutate one raw byte; even a replacement manifest cannot repair the ledger's raw SHA.
 tampered=tmp_path/'raw_tampered'; shutil.copytree(source,tampered); canonicalize_fixture(tampered)
 response=next(tampered.glob('*liquidations*.response.body')); response.write_bytes(response.read_bytes()+b' '); resign_manifest(tampered)
 try:gk.verify_capture(tampered)
 except ValueError as e:assert 'HASH_MISMATCH' in str(e)
 else:assert False
 fake=os.environ.get('GK_FAKE_BORROW_DIR')
 if fake:
  try:gk.verify_capture(fake)
  except (ValueError,RuntimeError) as e:assert any(s in str(e) for s in ('DERIVED_RESULT','CAPTURE_HASH','LEDGER_RAW','RESULT_LEDGER'))
  else:assert False

def resign_manifest(root):
 files=[]
 for f in sorted(root.iterdir()):
  if f.is_file() and f.name!='manifest.json': files.append({'path':f.name,'bytes':f.stat().st_size,'sha256':gk.sha(f.read_bytes())})
 (root/'manifest.json').write_text(json.dumps({'files':files,'generated_utc':'test'},sort_keys=True,indent=2)+'\n')

def canonicalize_fixture(root):
 result=json.loads((root/'result.json').read_text()); ledger=[json.loads(x) for x in (root/'request_ledger.jsonl').read_text().splitlines()]
 market=None; events=[]
 for row in ledger:
  p=json.loads((root/row['response_file']).read_bytes())
  if row['label'].startswith('markets_'): market=gk.market_identity(gk.market_rows(p))
  if row['label'].startswith('liquidations_'): events+=gk.tx_rows(p)
 end=max(r['variables']['where']['timestamp_lte'] for r in ledger if r['label'].startswith('liquidations_'))
 evaluation=gk.evaluate(market,events,datetime.fromtimestamp(end,timezone.utc))
 result['evaluation']=evaluation; result['coverage']['deduplicated_market_liquidations']=evaluation['unique_liquidations_7d']; result['coverage']['excluded_reason']=gk.EXCLUDED_REASON
 (root/'result.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n'); resign_manifest(root)

def test_canonical_chain_window_conflicts_and_collector_limits(tmp_path):
 t=datetime(2026,10,11,tzinfo=timezone.utc); ts=int(t.timestamp()); m=market()
 wrong=event(71,ts); wrong['chain']['id']=1
 future=event(72,ts+1)
 assert gk.evaluate(m,[wrong,future],t)['unique_rolling_24h']==0
 wrongmarket=dict(m); wrongmarket['chain']={'id':1,'network':'Robinhood Chain'}
 try:gk.evaluate(wrongmarket,[],t)
 except ValueError:pass
 else:assert False
 same=event(73,ts); conflicting=json.loads(json.dumps(same)); conflicting['data']['repaidAssets']='999999999'
 ev=gk.evaluate(m,[same,conflicting],t)
 assert ev['identity_conflicts']==1 and ev['unique_rolling_24h']=='UNKNOWN' and ev['trigger_24h_count_3'] is None
 assert gk.Collector(tmp_path/'accepted',tmp_path/'shared',budget=150).budget==150
 for budget in (0,151):
  try:gk.Collector(tmp_path/'out',tmp_path/'shared',budget=budget)
  except ValueError as e:assert '1_TO_150' in str(e)
  else:assert False
 try:gk.Collector(tmp_path/'out',tmp_path/'shared',budget=150,deadline_seconds=301)
 except ValueError as e:assert '1_TO_300' in str(e)
 else:assert False
 c=gk.Collector(tmp_path/'out',tmp_path/'shared',budget=150,deadline_seconds=1); c.started=time.monotonic()-2
 try:c.post('query',{},'must_not_send')
 except RuntimeError as e:assert 'WALL_DEADLINE_EXHAUSTED' in str(e)
 else:assert False


def test_parent_three_conflicting_identities_cannot_trigger():
 t=datetime(2026,10,11,tzinfo=timezone.utc);ts=int(t.timestamp());rows=[]
 for i in range(3):
  e=event(100+i,ts);rows.append(e);c=json.loads(json.dumps(e));c['data']['repaidAssets']='999999999';rows.append(c)
 v=gk.evaluate(market(),rows,t)
 assert v['identity_conflicts']==3 and v['known_rolling_24h_lower_bound']==0
 assert v['trigger_24h_count_3'] is None and v['trigger'] is None

def test_parent_outside_week_not_in_seven_day_identity_count():
 t=datetime(2026,10,11,tzinfo=timezone.utc);ts=int(t.timestamp())
 assert gk.evaluate(market(),[event(900,ts+1),event(901,ts-7*86400-1)],t)['unique_liquidations_7d']==0

def test_parent_missing_price_timestamp_is_unknown():
 t=datetime(2026,10,11,tzinfo=timezone.utc);e=event(902,int(t.timestamp()));e['market']['loanAsset']['price'].pop('timestamp')
 assert gk.evaluate(market(),[e],t)['gross_usd_7d']=='UNKNOWN'
