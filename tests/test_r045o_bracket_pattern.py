import importlib.util
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'tools/r045o_bracket_pattern.py'
s=importlib.util.spec_from_file_location('r045o',P);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
ADDR=lambda n:'0x'+format(n,'040x')
HASH=lambda n:'0x'+format(n,'064x')
def word(n): return format(n,'064x')
def receipt(i, fr, to, direction='01', hashnum=None, status='0x1', blockhash=None, extra=False):
 h=HASH(hashnum if hashnum is not None else i+1); bh=HASH(777 if blockhash is None else blockhash)
 # direction 01 means token0 in/token1 out; 10 is reverse.
 values=(1,0,0,1) if direction=='01' else (0,1,1,0)
 data='0x'+''.join(word(x) for x in (values if direction in ('01','10') else (0,0,0,0)))
 def log(index, topic=m.I.TOPIC_V2_SWAP, payload=data):
  return {'address':ADDR(900),'topics':[topic,'0x'+'0'*24+ADDR(901)[2:],'0x'+'0'*24+ADDR(902)[2:]],'data':payload,'transactionHash':h,'blockNumber':'0xa','blockHash':bh,'transactionIndex':hex(i),'logIndex':hex(index),'removed':False}
 logs=[log(0)]
 if direction=='unknown': logs=[log(0,payload='0x'+'00'*128)]
 if extra: logs.append(log(1))
 return h,{'transactionHash':h,'blockNumber':'0xa','blockHash':bh,'transactionIndex':hex(i),'from':fr,'to':to,'status':status,'gasUsed':'0x1','effectiveGasPrice':'0x2','logs':logs}
def scan(seq, conflicts=None):
 receipts={};
 for x in seq:
  h,r=x;receipts[h]=r
 d={'successful_receipts':{h:r for h,r in receipts.items() if r['status']=='0x1'},'failed_receipts':{h:r for h,r in receipts.items() if r['status']=='0x0'},'missing_receipts':{},'conflict_hashes':set(conflicts or ()),'audit':{'complete_block_numbers':[10]}}
 return m.scan(d,{ADDR(900):{'token0':ADDR(100),'token1':ADDR(101),'venue':'uniswap_v2','is_v2':True}})
def test_complete_production_scan_positive_and_direction_negative():
 seq=[receipt(0,ADDR(1),ADDR(20),'01'),receipt(1,ADDR(2),ADDR(21),'01'),receipt(2,ADDR(1),ADDR(20),'10')]
 rows,summary=scan(seq);assert summary['sequence_verified_complete_blocks']==1 and summary['evaluated_tuple_n']==1 and rows[0]['classification']=='OBSERVED_BRACKET_PATTERN'
 rows,_=scan([seq[0],seq[1],receipt(2,ADDR(1),ADDR(20),'01')]);assert rows[0]['classification']=='REJECTED'
def test_missing_address_and_cross_identity_rejected_weak_is_separate():
 q=[receipt(0,'',ADDR(20),'01'),receipt(1,ADDR(2),ADDR(21),'01'),receipt(2,'',ADDR(20),'10')]
 rows,_=scan(q);assert rows==[]
 q=[receipt(0,ADDR(1),ADDR(20),'01'),receipt(1,ADDR(2),ADDR(20),'01'),receipt(2,ADDR(1),ADDR(20),'10')]
 rows,_=scan(q);assert rows[0]['classification']=='REJECTED'
 q=[receipt(0,ADDR(1),ADDR(20),'01'),receipt(1,ADDR(2),ADDR(21),'01'),receipt(2,ADDR(1),ADDR(22),'10')]
 rows,_=scan(q);assert rows[0]['identity_layer']=='WEAK_FROM_ONLY'
def test_unknown_direction_and_multi_swap_are_barriers():
 seq=[receipt(0,ADDR(1),ADDR(20),'01'),receipt(1,ADDR(2),ADDR(21),'unknown'),receipt(2,ADDR(1),ADDR(20),'10'),receipt(3,ADDR(1),ADDR(20),'01')]
 rows,summary=scan(seq);assert rows==[] and summary['barrier_rejections']>=1
 seq=[receipt(0,ADDR(1),ADDR(20),'01'),receipt(1,ADDR(2),ADDR(21),'01',extra=True),receipt(2,ADDR(1),ADDR(20),'10')]
 rows,summary=scan(seq);assert rows==[] and summary['barrier_rejections']>=1
def test_failed_unknown_and_incomplete_blocks_isolate():
 seq=[receipt(0,ADDR(1),ADDR(20),'01'),receipt(1,ADDR(2),ADDR(21),'01',status='0x0'),receipt(2,ADDR(1),ADDR(20),'10')]
 rows,summary=scan(seq);assert rows==[]
 seq=[receipt(1,ADDR(1),ADDR(20),'01')]
 _,summary=scan(seq);assert summary['sequence_verified_complete_blocks']==0
def test_identity_helper_and_zero_candidate_degenerate():
 a={'hash':'bad','from':'','to':'','direction':{'in':'X','out':'Y'}}
 assert m.classify_tuple(a,a,a)==('REJECTED','IDENTITY_INVALID')
 rows,summary=scan([]);assert rows==[] and summary['degenerate'] and summary['economic_status']=='UNKNOWN'
def test_removed_and_cross_identity_logs_do_not_bridge():
 seq=[receipt(0,ADDR(1),ADDR(20),'01'),receipt(1,ADDR(2),ADDR(21),'01'),receipt(2,ADDR(1),ADDR(20),'10')]
 seq[1][1]['logs'][0]['removed']=True
 rows,summary=scan(seq);assert rows==[] and summary['barrier_rejections']>=1
 seq=[receipt(0,ADDR(1),ADDR(20),'01'),receipt(1,ADDR(2),ADDR(21),'01'),receipt(2,ADDR(1),ADDR(20),'10')]
 seq[1][1]['logs'][0]['transactionHash']=HASH(999)
 rows,summary=scan(seq);assert rows==[] and summary['reject_reasons'].get('identity_unknown_or_wrong',0)>0
def test_cash_observation_bad_transfer_and_negative_gas_are_unknown():
 h,r=receipt(0,ADDR(1),ADDR(20),'01'); e={'receipt':r,'hash':h,'blockHash':r['blockHash'],'idx_block':10,'idx':0}
 r['gasUsed']='-1'; r['logs'].append({'address':ADDR(3),'topics':[m.I.TOPIC_TRANSFER],'data':'0x','transactionHash':h,'blockNumber':'0xa','blockHash':r['blockHash'],'transactionIndex':'0x0','logIndex':'0x1','removed':False})
 cash=m.cash_observation(e);assert cash['status']=='UNKNOWN' and cash['gas_native_wei']=='UNKNOWN'

def test_receipt_conflict_isolates_block():
 seq=[receipt(0,ADDR(1),ADDR(20),'01'),receipt(1,ADDR(2),ADDR(21),'01'),receipt(2,ADDR(1),ADDR(20),'10')]
 rows,summary=scan(seq,{seq[1][0]});assert rows==[] and summary['sequence_verified_complete_blocks']==0
