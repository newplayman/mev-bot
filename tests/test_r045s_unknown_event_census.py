import csv, importlib.util, json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SP=importlib.util.spec_from_file_location('r045s_under_test',ROOT/'tools/r045s_unknown_event_census.py')
R=importlib.util.module_from_spec(SP);SP.loader.exec_module(R)

def word(n): return '0x'+format(n,'064x')
def mklog(tx,bn,idx,address,topic,data='0x',removed=False):
 return {'address':address,'topics':[] if topic is None else [topic],'data':data,'transactionHash':tx,'blockNumber':hex(bn),'blockHash':word(bn+100),'transactionIndex':'0x0','logIndex':hex(idx),'removed':removed}
def receipt(tx,bn,logs,status='0x1'):
 return {'transactionHash':tx,'blockNumber':hex(bn),'blockHash':word(bn+100),'transactionIndex':'0x0','status':status,'logs':logs}
def cache(path,records):
 path.write_text(''.join(json.dumps(x,separators=(',',':'))+'\n' for x in records))
def line(key,value): return [key,value]

def test_production_artifacts_from_cache_cover_identity_conflicts_and_counter_cases(tmp_path):
 unknown1=word(900);unknown2=word(901); unknown3=word(902); known=R.keccak(R.SIGS['erc20_transfer'])
 a1='0x'+'11'*20;a2='0x'+'22'*20;a3='0x'+'33'*20
 tx1=word(1);tx2=word(2);tx3=word(3); tx_conflict=word(4);tx_failed=word(5);tx_unknown=word(6);tx_removed=word(7);tx_bad=word(8);tx_anon=word(9);tx_bad_topic=word(10)
 r1=receipt(tx1,10,[mklog(tx1,10,0,a1,unknown1,'0x1234'),mklog(tx1,10,1,a1,known,'0x'+'00'*32)])
 r2=receipt(tx2,11,[mklog(tx2,11,0,a2,unknown1,'0xabcd'),mklog(tx2,11,1,a1,unknown2,'0x')])
 r3=receipt(tx3,12,[mklog(tx3,12,0,a3,unknown3,'0x00')])
 conflict_a=receipt(tx_conflict,13,[mklog(tx_conflict,13,0,a1,unknown1,'0x12')]); conflict_b=receipt(tx_conflict,13,[mklog(tx_conflict,13,0,a1,unknown2,'0x12')])
 failed=receipt(tx_failed,14,[mklog(tx_failed,14,0,a1,unknown1)],'0x0')
 unknown_status=receipt(tx_unknown,15,[mklog(tx_unknown,15,0,a1,unknown1)],None)
 removed=receipt(tx_removed,16,[mklog(tx_removed,16,0,a1,unknown1,removed=True)])
 bad=receipt(tx_bad,17,[mklog(tx_bad,17,0,a1,unknown1,'0xabc')])
 anon=receipt(tx_anon,18,[mklog(tx_anon,18,0,a1,None,'0x')])
 bad_topic=receipt(tx_bad_topic,19,[mklog(tx_bad_topic,19,0,a1,'0x1234','0x00')])
 # Same topic is split by emitter; same emitter is split by topic; exact duplicate record deduplicates.
 records=[line('eth_getTransactionReceipt',x) for x in (r1,r2,r3,r1,conflict_a,failed,unknown_status,removed,bad,anon,bad_topic)]
 records.extend([line('eth_getBlockReceipts[0x0a]',[r1,conflict_b]),line('eth_getLogs[fixture]',[mklog(word(77),20,0,a3,word(903),'0x00')])])
 cachep=tmp_path/'cache.jsonl';regp=tmp_path/'registry.json';out=tmp_path/'out';cache(cachep,records);regp.write_text(json.dumps({a1:{'label':'local-only'}}))
 s=R.write(out,[cachep],regp,check_sha=False)
 sm=json.loads((out/'summary.json').read_text()); groups=json.loads((out/'groups.json').read_text()); top=json.loads((out/'top20.json').read_text())
 with (out/'groups.csv').open() as f: csvrows=list(csv.DictReader(f))
 assert sm['totals']['receipt_records']==13
 assert sm['totals']['dedup_txs']==6
 assert sm['totals']['success_txs']==4
 assert sm['totals']['exact_duplicate_receipt_records']==2
 assert sm['totals']['receipt_log_records']>sm['totals']['deduplicated_receipt_log_rows']
 assert sm['totals']['failed_txs']==1 and sm['totals']['unknown_status_txs']==1
 assert sm['totals']['receipt_conflict_txs']==1 and sm['totals']['cross_source_conflict_txs']==1 and sm['totals']['removed_logs']==1
 assert sm['totals']['malformed_topics_or_data']==2 and sm['totals']['anonymous_logs']==1
 assert s['coverage']['getLogs_observation_rows']==1
 assert len(groups)==4 and len(top)==4 and len(csvrows)==4
 bykey={tuple(x['key']):x for x in groups}
 assert bykey[(a1,unknown1)]['unique_txs']==1
 assert bykey[(a2,unknown1)]['unique_txs']==1
 assert bykey[(a1,unknown2)]['unique_txs']==1
 assert bykey[(a3,unknown3)]['unique_txs']==1
 assert s['raw3'] and len(s['raw3'])==3
 assert all(x['source_receipt_line_sha256'] and x['receipt_payload_sha256'] for x in s['raw3'])
 assert sm['decision']['degenerate'] is True
 assert all(g['sample_status']=='DEGENERATE' and g['excluded_from_positive_judgment'] for g in groups)

def test_foreign_transaction_log_isolation_and_full_identity_neighbor_coverage(tmp_path):
 unknown=word(999); known=R.keccak(R.SIGS['erc20_transfer']); addr='0x'+'44'*20
 foreign_tx=word(201); actual_tx=word(202); bad_tx=word(203)
 foreign=receipt(foreign_tx,100,[mklog(word(200),100,0,addr,unknown)])
 logs=[mklog(actual_tx,100,0,addr,known),mklog(actual_tx,100,1,addr,unknown),mklog(actual_tx,100,2,addr,known)]
 actual=receipt(actual_tx,100,logs)
 bad=receipt(bad_tx,101,[mklog(bad_tx,101,0,addr,unknown,'0xabc')])
 cachep=tmp_path/'cache.jsonl';regp=tmp_path/'registry.json';out=tmp_path/'out'
 cache(cachep,[line('eth_getTransactionReceipt',r) for r in (foreign,actual,bad)]);regp.write_text('{}')
 s=R.write(out,[cachep],regp,check_sha=False); sm=json.loads((out/'summary.json').read_text())
 assert sm['totals']['success_txs']==1 and sm['totals']['dedup_txs']==1
 assert sm['totals']['invalid_receipts']==2 and sm['totals']['bad_logs']==1 and sm['totals']['malformed_topics_or_data']==1
 assert sm['totals']['unknown_success_logs']==1
 assert s['coverage']['success_blocks']==1 and s['coverage']['min_block']==100 and s['coverage']['max_block']==100
 ids=s['raw3'][0]['neighboring_log_identities']
 assert [x[4] for x in ids]==[0,1,2] and ids[1][0]==actual_tx
 assert sm['decision']['degenerate'] is True

def test_zero_groups_and_zero_denominator_are_reported_degenerate(tmp_path):
 cachep=tmp_path/'cache.jsonl';regp=tmp_path/'registry.json';cache(cachep,[]);regp.write_text('{}')
 s=R.write(tmp_path/'out',[cachep],regp,check_sha=False)
 assert s['decision']['degenerate'] is True
 assert s['totals'].get('dedup_txs',0)==0
