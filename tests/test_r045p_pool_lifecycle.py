import importlib.util, json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('r045p',ROOT/'tools/r045p_pool_lifecycle.py')
r=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(r)
def hx(n):return '0x'+format(n,'064x')
def datawords(*values):return '0x'+''.join(format(v,'064x') for v in values)
def addr(a):return '0x'+'0'*24+a.lower().removeprefix('0x').zfill(40)
def event(address,sig,topics,data,tx,block,ti,li):return {'address':address,'topics':[r.TOP[sig],*topics],'data':data,'transactionHash':tx,'blockNumber':hex(block),'transactionIndex':hex(ti),'logIndex':hex(li),'blockHash':hx(block+1000)}
def v2_fixture(tmp_path,status='0x1',add_swap=True):
 cache=tmp_path/'rpc.jsonl';registry=tmp_path/'registry.json';registry.write_text('{}')
 token0='0x'+'1'*40;token1='0x'+'2'*40;pool='0x'+'a'*40;tx='0x'+'c'*64
 logs=[event('0x'+'f'*40,'v2_pair_created',[addr(token0),addr(token1)],datawords(int(pool,16),1),tx,200,0,0),event(pool,'v2_sync',[],datawords(1000,2000),tx,200,0,1)]
 if add_swap:logs.append(event(pool,'v2_swap',[addr('0x'+'3'*40),addr('0x'+'4'*40)],datawords(10,0,0,20),tx,200,0,2))
 receipt={'transactionHash':tx,'blockNumber':'0xc8','blockHash':hx(1200),'transactionIndex':'0x0','status':status,'logs':logs}
 cache.write_text(''.join(json.dumps(x,separators=(',',':'))+'\n' for x in [['eth_getBlockReceipts[200]',[receipt]],['eth_getLogs[200,200]',logs]]))
 return cache,registry
def v3_shape_fixture(tmp_path):
 cache=tmp_path/'v3.jsonl';registry=tmp_path/'registry.json';registry.write_text('{}')
 token0='0x'+'1'*40;token1='0x'+'2'*40;pool='0x'+'a'*40;tx='0x'+'b'*64
 logs=[event('0x'+'f'*40,'v3_pool_created',[addr(token0),addr(token1),hx(500)],datawords(60,int(pool,16)),tx,100,0,0),event(pool,'v3_initialize',[],datawords(2**96,0),tx,100,0,1)]
 receipt={'transactionHash':tx,'blockNumber':'0x64','blockHash':hx(1100),'transactionIndex':'0x0','status':'0x1','logs':logs}
 cache.write_text(''.join(json.dumps(x,separators=(',',':'))+'\n' for x in [['eth_getBlockReceipts[100]',[receipt]],['eth_getLogs[100,100]',logs]]))
 return cache,registry
def test_runtime_keccak_pipeline_marks_unproven_v3_initialize_shape_only(tmp_path):
 cache,registry=v3_shape_fixture(tmp_path);d=r.run([cache],registry)
 assert r.TOP['v3_pool_created']==r.r045i.get_keccak256(r.SPECS['v3_pool_created'])
 assert d['candidate_count']==0 and d['lifecycle']==[]
 assert d['raw3_candidates'][0]['event_evidence_status']=='EVENT_SHAPE_ONLY'
def test_v2_real_pipeline_orders_creation_sync_swap_in_one_tx(tmp_path):
 cache,registry=v2_fixture(tmp_path);d=r.run([cache],registry)
 assert d['candidate_count']==1;row=d['lifecycle'][0]
 assert row['creation_pos']==[200,0,0] and row['snapshot_pos']==[200,0,1]
 assert row['first_observed_swap_pos']==[200,0,2]
 assert row['first_swap_status']=='SAME_TX_SEQUENCE_NOT_PUBLICLY_AHEAD'
 assert row['protocol_shape']=='v2_sync_observed_reserves_snapshot'
 assert row['snapshot_semantics'].startswith('first_observed_reserves')
 assert row['window_complete'] is False and row['same_tx_public_opportunity'] is False
 assert row['economics'].startswith('UNKNOWN')
 raw=d['raw3_candidates'][0]
 assert Path(raw['source_path']).is_absolute() and raw['source_sha256']
 assert Path(raw['creation_event']['source_path']).is_absolute() and raw['creation_event']['source_sha256']
 assert Path(raw['first_successful_swap_event']['source_path']).is_absolute() and raw['first_successful_swap_event']['source_sha256']
def test_failed_receipt_does_not_qualify(tmp_path):
 cache,registry=v2_fixture(tmp_path,status='0x0');d=r.run([cache],registry)
 assert d['candidate_count']==0 and d['lifecycle']==[]
def test_missing_swap_is_unknown_not_zero_or_first(tmp_path):
 cache,registry=v2_fixture(tmp_path,add_swap=False);d=r.run([cache],registry);row=d['lifecycle'][0]
 assert row['first_observed_swap_pos'] is None and row['first_swap_status']=='UNKNOWN'
 assert row['window_complete'] is False
def test_malformed_layout_is_not_decoded():
 assert r.decode('v3_initialize',[r.TOP['v3_initialize']],'0x'+'0'*63) is None
 assert r.decode('v2_sync',[r.TOP['v2_sync']],datawords(1,2)+('00'*32)) is None
 assert r.decode('v3_initialize',[r.TOP['v3_initialize']],datawords(1<<160,0)) is None

def test_run_pipeline_does_not_borrow_success_for_same_hash_different_payload(tmp_path):
 cache,registry=v2_fixture(tmp_path)
 rows=[json.loads(x) for x in cache.read_text().splitlines()]
 impostor=dict(rows[1][1][2]);impostor['data']=datawords(999,0,0,1)
 rows[1][1][2]=impostor
 cache.write_text(''.join(json.dumps(x)+'\n' for x in rows))
 d=r.run([cache],registry)
 assert d['candidate_count']==1
 assert d['lifecycle'][0]['first_observed_swap_pos'] is None
 assert d['lifecycle'][0]['window_directional_swaps'] is None

def test_run_pipeline_sorts_shuffled_receipt_events_by_position(tmp_path):
 cache,registry=v2_fixture(tmp_path)
 rows=[json.loads(x) for x in cache.read_text().splitlines()]
 rows[0][1][0]['logs'].reverse()
 rows[1][1].reverse()
 cache.write_text(''.join(json.dumps(x)+'\n' for x in rows))
 d=r.run([cache],registry);row=d['lifecycle'][0]
 assert row['creation_pos']==[200,0,0] and row['snapshot_pos']==[200,0,1]
 assert row['first_observed_swap_pos']==[200,0,2]

def test_run_pipeline_isolates_removed_and_wrong_blockhash_receipt_logs(tmp_path):
 cache,registry=v2_fixture(tmp_path)
 rows=[json.loads(x) for x in cache.read_text().splitlines()]
 rows[0][1][0]['logs'][0]['blockHash']=hx(99999)
 rows[0][1][0]['logs'][1]['removed']=True
 cache.write_text(''.join(json.dumps(x)+'\n' for x in rows))
 d=r.run([cache],registry)
 assert d['candidate_count']==0
 assert d['lifecycle']==[]

def test_run_pipeline_rejects_each_wrong_root_log_identity_field(tmp_path):
 for field,value in [('transactionHash','0x'+'f'*64),('blockNumber','0xc9'),('blockHash',hx(99999)),('transactionIndex','0x1'),('logIndex','-1')]:
  case=tmp_path/field;case.mkdir()
  cache,registry=v2_fixture(case)
  rows=[json.loads(x) for x in cache.read_text().splitlines()]
  rows[0][1][0]['logs'][0][field]=value
  cache.write_text(''.join(json.dumps(x)+'\n' for x in rows))
  d=r.run([cache],registry)
  assert d['candidate_count']==0,field
  assert d['lifecycle']==[],field

def test_run_pipeline_excludes_failed_swap_from_success_window(tmp_path):
 cache,registry=v2_fixture(tmp_path)
 rows=[json.loads(x) for x in cache.read_text().splitlines()]
 tx='0x'+'d'*64
 failed_log=event('0x'+'a'*40,'v2_swap',[addr('0x'+'3'*40),addr('0x'+'4'*40)],datawords(9,0,0,7),tx,201,0,0)
 receipt={'transactionHash':tx,'blockNumber':'0xc9','blockHash':hx(1201),'transactionIndex':'0x0','status':'0x0','logs':[failed_log]}
 rows.extend([['eth_getBlockReceipts[201]',[receipt]],['eth_getLogs[201,201]',[failed_log]]])
 cache.write_text(''.join(json.dumps(x)+'\n' for x in rows))
 d=r.run([cache],registry);row=d['lifecycle'][0]
 assert row['window_observed_lower_bound_transactions']==1
 assert row['window_transactions'] is None
 assert row['window_directional_swaps'] is None
 assert any(x['class']=='RECEIPT_FAILED' for x in row['unknown_observed_swaps'])

def test_fixed_input_sha_mismatch_stops(monkeypatch,tmp_path):
 files=[]
 for n in ('revenue','tactics','registry'):
  p=tmp_path/n;p.write_text(n);files.append(p)
 monkeypatch.setattr(r,'REVENUE',files[0]);monkeypatch.setattr(r,'TACTICS',files[1]);monkeypatch.setattr(r,'REGISTRY',files[2])
 monkeypatch.setattr(r,'EXPECTED_INPUT_SHA',{str(p):'0'*64 for p in files})
 import pytest
 with pytest.raises(ValueError,match='fixed input SHA mismatch'):
  r.run((files[0],files[1]),files[2])

def test_gap_between_complete_receipt_blocks_keeps_first_swap_unknown(tmp_path):
 cache,registry=v2_fixture(tmp_path,add_swap=False)
 rows=[json.loads(x) for x in cache.read_text().splitlines()]
 tx='0x'+'e'*64;swap=event('0x'+'a'*40,'v2_swap',[addr('0x'+'3'*40),addr('0x'+'4'*40)],datawords(9,0,0,7),tx,202,0,0)
 rec={'transactionHash':tx,'blockNumber':'0xca','blockHash':hx(1202),'transactionIndex':'0x0','status':'0x1','logs':[swap]}
 rows.extend([['eth_getBlockReceipts[202]',[rec]],['eth_getLogs[202,202]',[swap]]])
 cache.write_text(''.join(json.dumps(x)+'\n' for x in rows))
 d=r.run([cache],registry);row=d['lifecycle'][0]
 assert row['first_observed_swap_pos']==[202,0,0]
 assert row['first_swap_status']=='UNKNOWN'

def test_conflicting_creation_events_for_same_pool_do_not_link(tmp_path):
 cache,registry=v2_fixture(tmp_path,add_swap=False)
 rows=[json.loads(x) for x in cache.read_text().splitlines()]
 altered=dict(rows[0][1][0]['logs'][0]);altered['logIndex']='0x3';altered['topics'][1]=addr('0x'+'5'*40)
 rows[0][1][0]['logs'].append(altered)
 rows[1][1].append(altered)
 cache.write_text(''.join(json.dumps(x)+'\n' for x in rows))
 d=r.run([cache],registry)
 assert d['candidate_count']==0
 assert d['lifecycle']==[]

def test_loader_removed_receipt_conflict_block_is_not_called_complete(tmp_path):
 cache,registry=v2_fixture(tmp_path)
 rows=[json.loads(x) for x in cache.read_text().splitlines()]
 conflicting=dict(rows[0][1][0]);conflicting['status']='0x0'
 rows.append(['eth_getTransactionReceipt['+conflicting['transactionHash']+']',conflicting])
 cache.write_text(''.join(json.dumps(x)+'\n' for x in rows))
 d=r.run([cache],registry)
 assert d['loader']['excluded_conflict_transactions']==1
 assert d['coverage']['receipt_complete_blocks']==0
 assert d['candidate_count']==0
