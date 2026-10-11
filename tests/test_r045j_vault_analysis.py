import importlib.util
import json
import tempfile
from pathlib import Path

P=Path(__file__).resolve().parents[1]/'tools/r045j_vault_analysis.py'
S=importlib.util.spec_from_file_location('r045j',P); m=importlib.util.module_from_spec(S); S.loader.exec_module(m)
ZERO='0x'+'0'*40; A='0x'+'1'*40; B='0x'+'2'*40
def addr(x):return '0x'+'0'*24+x[2:]
def word(n):return f'{n:064x}'
def log(kind,topics=None,data=None):
 sig=m.TOP[kind]; return {'address':A,'topics':[sig]+(topics or []),'data':data or '0x','logIndex':'0x1'}
def test_runtime_topics_and_valid_shapes():
 assert len(m.TOP)==3 and all(len(v)==66 for v in m.TOP.values())
 assert m.parse_log(log('deposit',[addr(A),addr(B)],'0x'+word(5)+word(2)))[0]['assets']==5
 assert m.parse_log(log('withdraw',[addr(A),addr(B),addr(A)],'0x'+word(5)+word(2)))[0]['shares']==2
def test_padding_topic_count_truncated_overlong_are_rejected():
 x,e=m.parse_log(log('deposit',['0x'+'1'*64,addr(B)],'0x'+word(1)+word(1)));assert x is None and e=='address_padding_or_topic'
 for data in ('0x'+word(1), '0x'+word(1)+word(1)+word(1)):
  x,e=m.parse_log(log('deposit',[addr(A),addr(B)],data));assert x is None and e.startswith('data_')
 x,e=m.parse_log(log('withdraw',[addr(A),addr(B)],'0x'+word(1)+word(1)));assert x is None and e=='topic_count'
def test_zero_shares_degenerate_decision_variables():
 s=m.decision(1,0,0,0,0);assert s['tier']=='STANDBY_UNKNOWN' and s['excluded_degenerate_from_total']
def test_missing_underlying_never_economic_or_arbitrage():
 assert m.decision(4,0,0,0,0)['tier']=='STANDBY_UNKNOWN'
 assert m.decision(1,0,0,0,0)['tier']=='STANDBY_UNKNOWN'
def test_pipeline_excludes_failed_internal_conflict_and_dedups_transfer_side():
 def mklog(t0,topics,data,index):return {'address':A,'topics':topics,'data':data,'logIndex':hex(index)}
 dep=mklog(m.TOP['deposit'],[m.TOP['deposit'],addr(A),addr(B)],'0x'+word(80)+word(10),0)
 mint=mklog(m.TOP['transfer'],[m.TOP['transfer'],addr(ZERO),addr(B)],'0x'+word(10),1)
 bad1=mklog(m.TOP['deposit'],[m.TOP['deposit'],addr(A),addr(B)],'0x'+word(4)+word(1),0)
 bad2=dict(bad1,data='0x'+word(9)+word(1))
 no_transfer=mklog(m.TOP['deposit'],[m.TOP['deposit'],addr(A),addr(B)],'0x'+word(12)+word(3),0)
 zero=mklog(m.TOP['deposit'],[m.TOP['deposit'],addr(A),addr(B)],'0x'+word(0)+word(0),0)
 def rec(tx,status,logs):return {'transactionHash':tx,'blockNumber':'0x10','status':status,'logs':logs}
 row=['eth_getBlockReceipts[\"0x10\"]',[rec('0x'+'a'*64,'0x1',[dep,mint]),rec('0x'+'b'*64,'0x0',[dep]),rec('0x'+'c'*64,'0x1',[bad1,bad2]),rec('0x'+'d'*64,'0x1',[no_transfer]),rec('0x'+'e'*64,'0x1',[zero])]]
 with tempfile.NamedTemporaryFile('w',delete=False) as f:json.dump(row,f);path=f.name
 try:
  summary,events,candidates,pairs,rej,gaps,receipts,ranges,changes=m.analyze([Path(path)])
  assert summary['counts']['deposit']==3 and len(candidates)==3
  assert candidates[0]['share_transfer_correlated'] and candidates[0]['asset_cashflow_status']=='SHARE_SIDE_ONLY_UNDERLYING_UNKNOWN'
  assert candidates[1]['share_transfer_correlated'] is False and candidates[1]['asset_cashflow_status']=='UNKNOWN'
  assert candidates[2]['status']=='DEGENERATE' and summary['decision']['candidate_n']==2
  assert summary['coverage']['failed']==1 and summary['counts']['internal_log_conflicts']==1
  assert summary['verified_cashflow_n']==0 and summary['economic_sample_n']==0
 finally:pass
