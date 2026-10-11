import importlib.util, json, csv
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sp=importlib.util.spec_from_file_location('r045r',ROOT/'tools/r045r_vault_amm_visibility.py')
r=importlib.util.module_from_spec(sp);sp.loader.exec_module(r)
VA='0x'+'11'*20; VB='0x'+'22'*20; TOK0='0x'+'33'*20; TOK1='0x'+'44'*20
def word(n):return f'{n:064x}'
def event(tx,emitter,pid,li):
 return {'address':emitter,'topics':[r.keccak(r.SIG['balancer_v2_swap']),'0x'+pid,'0x'+'0'*24+TOK0[2:],'0x'+'0'*24+TOK1[2:]],'data':'0x'+word(123)+word(456),'transactionHash':'0x'+tx*64,'blockNumber':'0x10','blockHash':'0x'+'ab'*32,'transactionIndex':'0x0','logIndex':hex(li),'removed':False}
def receipt(x,status='0x1'):
 return {'transactionHash':x['transactionHash'],'blockNumber':x['blockNumber'],'blockHash':x['blockHash'],'transactionIndex':x['transactionIndex'],'status':status,'from':TOK0,'to':x['address'],'gasUsed':'0x5208','effectiveGasPrice':'0x3b9aca00','logs':[x]}
def put(p,rows):p.write_text(''.join(json.dumps(x,separators=(',',':'))+'\n' for x in rows))
def cache(path,receipts,observations):
 rows=[['eth_getTransactionReceipt',x] for x in receipts]+[['eth_getLogs',observations]]
 put(path,rows)
def test_runtime_keccak_topics_and_dynamic_event_not_decoded():
 assert r.keccak(r.SIG['balancer_v2_swap'])=='0x2170c741c41531aec20e7c107c24eecfdd15e69c9bb0a8dd37b1840b9e0b207b'
 assert r.keccak(r.SIG['balancer_pool_balance_changed'])=='0xe5ce249087ce04f05a957192435400fd97868dba0e6a4b4c049abf8af80dae78'
 assert 'balancer_pool_balance_changed' in r.TOPICS.values()
def test_production_artifacts_pool_identity_and_three_receipt_positives(tmp_path):
 a=event('1',VA,'aa'*32,0); b=event('2',VA,'bb'*32,0); c=event('3',VB,'aa'*32,0)
 ra,rb,rc=receipt(a),receipt(b),receipt(c)
 ra['logs'][0].pop('removed') # Standard receipt logs may omit the getLogs-only removed flag.
 src=tmp_path/'cache.jsonl';cache(src,[ra,rb,rc],[a,b,c]);reg=tmp_path/'registry.json';reg.write_text('{}')
 out=tmp_path/'artifact';s=r.write_artifacts(out,[src],reg,check_sha=False)
 assert s['counts']['receipt_backed_success_rows']==3 and s['counts']['decoded_candidate_shape_rows']==3
 assert len(json.loads((out/'events.json').read_text()))==3
 with (out/'events.csv').open() as f: rows=list(csv.DictReader(f))
 assert len(rows)==3 and {(x['emitter'],x['pool_id']) for x in rows}=={(VA,'0x'+'aa'*32),(VA,'0x'+'bb'*32),(VB,'0x'+'aa'*32)}
 assert all(x['verification']=='PRIMARY_UNKNOWN' and x['cashflow_status'].startswith('UNKNOWN') for x in rows)
 assert len({x['pool_key'] for x in rows})==3 and s['counts']['verified_deployment_rows']==0
def test_production_rejects_conflict_malformed_removed_failed_and_dynamic_shape(tmp_path):
 ok=event('4',VA,'cc'*32,0); wrong=dict(ok);wrong['data']='0x'+word(9)+word(8)
 failed=event('5',VA,'dd'*32,1); removed=event('6',VA,'ee'*32,2);removed['removed']=True
 malformed=event('7',VA,'ff'*32,3);malformed['topics']=malformed['topics'][:3]
 dyn=event('8',VA,'00'*32,4);dyn['topics']=[r.keccak(r.SIG['balancer_pool_balance_changed']),'0x'+'00'*32,dyn['topics'][2]]
 normal=dict(ok);normal['transactionHash']='0x'+'ef'*32;normal['topics']=[r.keccak('Swap(address,uint256,uint256,uint256,uint256,address)')]
 src=tmp_path/'cache.jsonl';cache(src,[receipt(ok),receipt(failed,'0x0'),receipt(removed),receipt(malformed),receipt(dyn)],[wrong,failed,removed,malformed,dyn,normal])
 reg=tmp_path/'registry.json';reg.write_text('{}');out=tmp_path/'art';s=r.write_artifacts(out,[src],reg,False)
 rows=json.loads((out/'events.json').read_text())
 assert all(x['transaction_hash']!=ok['transactionHash'] for x in rows) # bad observation cannot borrow receipt
 assert not any(x['receipt_backed'] for x in rows)
 assert s['rejections']['conflict_identity_or_receipt_hash']>=1
 assert s['rejections']['topic_shape_only_dynamic_event_not_decoded']>=1
 assert s['removed_rows']==2 and s['counts']['verified_deployment_rows']==0
 assert s['conclusion_basis']['degenerate'] is True
 with (out/'raw3.csv').open() as f: raw=list(csv.DictReader(f))
 assert any(x['classification']=='NORMAL_SWAP_NEGATIVE_NOT_TARGET' for x in raw)
 assert all(x['classification'] in ('NORMAL_SWAP_NEGATIVE_NOT_TARGET','EVENT_SHAPE_ONLY') for x in raw)
 neg=next(x for x in raw if x['classification']=='NORMAL_SWAP_NEGATIVE_NOT_TARGET')
 assert neg['transaction_hash'] and neg['block_hash'] and neg['source_path'].startswith('/') and neg['source_line_sha256']
def test_unknown_failed_receipt_and_zero_case_are_separate_layers(tmp_path):
 x=event('9',VA,'12'*32,0);unknown=event('a',VA,'34'*32,1);src=tmp_path/'c.jsonl';cache(src,[receipt(x,'0x0'),receipt(unknown,'0x2')],[x,unknown]);reg=tmp_path/'r.json';reg.write_text('{}')
 s=r.run([src],reg,False)
 assert s['counts']['receipt_backed_success_rows']==0
 assert s['events'][0]['receipt_status']=='FAILED' and s['events'][0]['receipt_backed'] is False
 assert s['counts']['receipt_topic_rows']==2 and s['counts']['decoded_candidate_shape_rows']==1
 empty=tmp_path/'empty';put(empty,[]);z=r.run([empty],reg,False)
 assert z['conclusion_basis']['degenerate'] and z['counts']['total_topic_rows_both_layers']==0

def test_production_artifacts_isolate_full_receipt_conflicts_and_transport_duplicates(tmp_path):
 # Three independent success receipts retain the required (emitter,poolId) separation.
 a=event('b',VA,'aa'*32,0); b=event('c',VA,'bb'*32,0); c=event('d',VB,'aa'*32,0)
 # Same tx/head but a second receipt has a different complete log set (root review regression).
 x=event('e',VA,'cc'*32,0); y=event('e',VA,'dd'*32,1)
 # Byte-identical duplicate log in a receipt is transport duplication, not a second event.
 dup=event('f',VB,'ee'*32,0)
 # Same tx success conflicts with unknown and failed receipt records; neither may lend success.
 u=event('1',VA,'12'*32,0); f=event('2',VA,'23'*32,0)
 # Observation metadata differs from its receipt position, so it cannot borrow that receipt.
 cross=event('3',VB,'34'*32,0); cross_obs=dict(cross,blockNumber='0x11',blockHash='0x'+'cd'*32,transactionIndex='0x1')
 # Invalid status and removed logs remain isolated.
 bad=event('4',VB,'45'*32,0); rem=event('5',VB,'56'*32,0); rem['removed']=True
 receipts=[receipt(z) for z in (a,b,c,x,dup,u,f,cross,bad,rem)]
 receipts[3]['logs']=[x]; receipts.append({**receipt(y),'logs':[y]})
 receipts[4]['logs']=[dup,dict(dup)]
 receipts.extend([{**receipt(u),'status':'pending'}, {**receipt(f),'status':'0x0'}])
 receipts[-5]['status']='0x9'
 # Header and gas/account fields are part of whole-receipt identity, even when logs match.
 extra_obs=[]
 for txid,field,value in [('10','gasUsed','0x5209'),('11','effectiveGasPrice','0x3b9aca01'),('12','from','0x'+'77'*20),('13','to','0x'+'88'*20),('14','blockHash','0x'+'cd'*32),('15','transactionIndex','0x1')]:
  z=event(txid,VA,'67'*32,0); base=receipt(z); variant={**base,field:value}
  if field=='blockHash': variant['logs']=[dict(z,blockHash=value)]
  if field=='transactionIndex': variant['logs']=[dict(z,transactionIndex=value)]
  receipts.extend([base,variant]); extra_obs.append(z)
 src=tmp_path/'production.jsonl'; cache(src,receipts,[a,b,c,x,y,dup,u,f,cross_obs,bad,rem]+extra_obs)
 reg=tmp_path/'registry.json';reg.write_text('{}');out=tmp_path/'artifact';s=r.write_artifacts(out,[src],reg,False)
 summary=json.loads((out/'summary.json').read_text()); rows=json.loads((out/'events.json').read_text())
 with (out/'events.csv').open() as fh: csvrows=list(csv.DictReader(fh))
 assert summary['counts']['receipt_backed_success_rows']==5
 assert summary['receipt_full_fingerprint_conflict_count']>=1 and summary['receipt_hash_conflict_count']>=4
 assert len(rows)==len(csvrows)==6
 assert {(z['emitter'],z['pool_id']) for z in rows if z['receipt_backed']} >= {(VA,'0x'+'aa'*32),(VA,'0x'+'bb'*32),(VB,'0x'+'aa'*32)}
 assert any(z['transaction_hash']==cross['transactionHash'] and z['block_number']==17 and not z['receipt_backed'] for z in rows)
 assert len([z for z in rows if z['transaction_hash']==dup['transactionHash']])==1
 assert not any(z['transaction_hash'] in {x['transactionHash'],u['transactionHash'],f['transactionHash'],bad['transactionHash'],rem['transactionHash']} and z['receipt_backed'] for z in rows)
 assert summary['coverage']['receipt_batch_interval_evidence']['expected_source_sha256']==r.P_SUMMARY_SHA
 manifest=json.loads((out/'artifact_sha256.json').read_text())
 assert str(r.P_SUMMARY.resolve()) in manifest
 assert s['counts']['decoded_candidate_shape_rows']>=3

def test_coverage_fixed_source_mismatch_is_unknown(tmp_path,monkeypatch):
 fake=tmp_path/'summary.json';fake.write_text(json.dumps({'coverage':{'receipt_complete_blocks':999,'min_complete_block':1,'max_complete_block':1000}}))
 monkeypatch.setattr(r,'P_SUMMARY',fake)
 # Empty cache input is sufficient to exercise artifact generation and must not trust arbitrary coverage JSON.
 src=tmp_path/'cache.jsonl';put(src,[]);reg=tmp_path/'registry.json';reg.write_text('{}')
 s=r.write_artifacts(tmp_path/'artifact',[src],reg,False)
 evidence=s['coverage']['receipt_batch_interval_evidence']
 assert evidence['source_status']=='UNKNOWN_MISSING_OR_SHA_MISMATCH'
 assert evidence['coverage_numeric_status']=='UNKNOWN' and evidence['complete_receipt_batch_blocks'] is None
