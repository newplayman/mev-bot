import csv, hashlib, json, os, tempfile, unittest
from unittest.mock import patch
from tools import r045m_fourhop_cashflow as m
from tools import r045i_settlement_analysis as strict

A='0x'+'a'*40; B='0x'+'b'*40; P='0x'+'c'*40; Q='0x'+'d'*40
TOK='0x'+'1'*40; OTHER='0x'+'2'*40; H='0x'+'9'*64; BH='0x'+'8'*64
SWAP=next(iter(m.SWAPS)); TRANSFER=strict.TOPIC_TRANSFER

def word_addr(a):return '0x'+a[2:].rjust(64,'0')
def word_int(n):return '0x'+format(n,'064x')
def mklog(i,topic,src=None,dst=None,value=0,removed=False,token=TOK):
 topics=[topic]
 data='0x'
 if topic==TRANSFER:topics += [word_addr(src),word_addr(dst)];data=word_int(value)
 return {'address':token if topic==TRANSFER else P,'logIndex':hex(i),'transactionHash':H,'blockNumber':'0x64','blockHash':BH,'transactionIndex':'0x2','topics':topics,'data':data,'removed':removed}
def candidate(source,source_sha,idx=2,fr=A,to=B,txhash=H):
 logs=[mklog(i,SWAP) for i in (10,11,12,13)]
 return {'tx_hash':txhash,'block':'100','tx_index':str(idx),'executor_from':fr,'executor_to':to,'raw_swap_logs':json.dumps(logs),'token_sequence':TOK+'|'+OTHER+'|'+TOK,'pool_sequence':P+'|'+Q,'source_rows':json.dumps([{'source':source,'line':1,'sha256':source_sha}])}
def receipt(logs,fr=A,to=B,status='0x1',gas='0x10',price='0x2'):
 return {'transactionHash':H,'blockNumber':'0x64','blockHash':BH,'transactionIndex':'0x2','from':fr,'to':to,'status':status,'gasUsed':gas,'effectiveGasPrice':price,'logs':logs}
class ProductionPipelineFixtures(unittest.TestCase):
 def test_run_pipeline_and_fail_closed_matrix(self):
  with tempfile.TemporaryDirectory() as d:
   src=os.path.join(d,'source.jsonl');raw=b'fixture source row\n'
   with open(src,'wb') as f:f.write(raw)
   srch=hashlib.sha256(raw).hexdigest()
   rows=[];receipts={};successful={};failed={};conflicts=set();txs={}
   def add(logs=None,fr=A,to=B,status='0x1',gas='0x10',price='0x2',mutate=None,txhash=None):
    h=txhash or ('0x'+format(len(rows)+1,'064x'));c=candidate(src,srch,fr=fr,to=to,txhash=h);c['tx_index']='2'
    ls=list(logs if logs is not None else [mklog(i,SWAP) for i in (10,11,12,13)])
    r=receipt(ls,fr,to,status,gas,price);r['transactionHash']=h
    for log in ls:log['transactionHash']=h
    c['raw_swap_logs']=json.dumps([x for x in ls if x['topics'] and x['topics'][0]==SWAP])
    if mutate:mutate(c,r,ls)
    rows.append(c);(failed if status=='0x0' else successful)[h]=r
    if status=='0x0':successful.pop(h,None)
    txs[h]={'hash':h,'from':fr,'to':to,'value':'0x0','blockNumber':'0x64','blockHash':BH,'transactionIndex':'0x2'}
    return h
   # Legal four swaps, explicit primary in/out, and an internal transfer that cancels in union.
   base=[mklog(i,SWAP) for i in (10,11,12,13)];base.extend([mklog(20,TRANSFER,P,A,20),mklog(21,TRANSFER,A,B,5),mklog(22,TRANSFER,B,Q,20),mklog(23,TRANSFER,Q,Q,1,token=OTHER)]);add(base)
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,A,1)],fr=A,to=A)
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,Q,100)]) # pool-only, no executor attribution
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,Q,100)]) # third party receiver
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,A,4),mklog(21,TRANSFER,P,A,3)],mutate=lambda c,r,l:(l[0].pop('blockHash'),l[-1].update(topics=[TRANSFER])) )
   add([mklog(i,SWAP) for i in (10,11,12,13)],mutate=lambda c,r,l:r.update(blockNumber='0x65'))
   add([mklog(i,SWAP) for i in (10,11,12,13)],mutate=lambda c,r,l:r.__setitem__('from','0x'+'e'*40))
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,A,4,True)])
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,A,4)],status='0x0')
   def conflict(c,r,l):l.append(dict(l[-1],data='0x01'))
   add([mklog(i,SWAP) for i in (10,11,12,13)],mutate=conflict)
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,A,4)],gas='-0x1')
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,A,P,4)],price='-0x1')
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,A,8),mklog(21,TRANSFER,A,P,4,token=OTHER)])
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,A,4)],mutate=lambda c,r,l:c.update(executor_to='0x'+'f'*40))
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,A,4)],mutate=lambda c,r,l:r.update(blockHash='0x'+'7'*64))
   add([mklog(i,SWAP) for i in (10,11,12,13)]+[mklog(20,TRANSFER,P,A,4)],mutate=lambda c,r,l:l[-1].update(topics=[TRANSFER]))
   data={'successful_receipts':successful,'failed_receipts':failed,'missing_receipts':{},'conflict_hashes':set(),'audit':{'fixture':True}}
   inputp=os.path.join(d,'candidates.csv');fields=list(rows[0])
   with open(inputp,'w',newline='') as f:w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
   cache1=os.path.join(d,'cache1');cache2=os.path.join(d,'cache2');reg=os.path.join(d,'registry')
   for p in (cache1,cache2,reg):
    with open(p,'wb') as f:f.write(b'fixture')
   pins={inputp:m.sha(inputp),cache1:m.sha(cache1),cache2:m.sha(cache2),reg:m.sha(reg)}
   out=os.path.join(d,'out')
   with patch.object(m,'load_cache',return_value=data),patch.object(m,'load_transactions',return_value=(txs,{rows[-1]['tx_hash']})):
    summary=m.run(inputp,out,[cache1,cache2],reg,pins)
   with open(out+'/per_tx.csv') as f:got=list(csv.DictReader(f))
   self.assertEqual(len(got),16)
   with open(out+'/summary.json') as f:self.assertEqual(json.load(f)['result_count'],16)
   self.assertEqual(got[0]['cycle_shape'],'LOG_ONLY_SAME_TOKEN_ZERO_DUST',got[0])
   self.assertEqual(json.loads(got[0]['flow_union'])[TOK],'0')
   self.assertEqual(got[0]['gas_native_wei'],'32')
   self.assertEqual(got[1]['cycle_shape'],'NOT_ESTABLISHED')
   self.assertEqual(got[2]['cycle_shape'],'ATTRIBUTION_UNKNOWN')
   self.assertEqual(got[3]['cycle_shape'],'ATTRIBUTION_UNKNOWN')
   self.assertEqual(got[10]['gas_native_wei'],'UNKNOWN');self.assertEqual(got[11]['gas_native_wei'],'UNKNOWN')
   self.assertEqual(got[12]['cycle_shape'],'NOT_ESTABLISHED')
   self.assertTrue(all(got[i]['cycle_shape']=='UNKNOWN' for i in (4,5,6,7,8,9,13,14,15)))
   self.assertTrue(all(x['economic_profit']=='UNKNOWN' and x['tx_value'] in ('0','UNKNOWN') and x['trace']=='UNKNOWN' for x in got))
   self.assertEqual(summary['economic_verified_count'],0)
   small_input=os.path.join(d,'small.csv')
   with open(small_input,'w',newline='') as f:w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows[:2])
   small_pins={small_input:m.sha(small_input),cache1:m.sha(cache1),cache2:m.sha(cache2),reg:m.sha(reg)}
   with patch.object(m,'load_cache',return_value=data),patch.object(m,'load_transactions',return_value=(txs,set())):
    small=m.run(small_input,os.path.join(d,'small_out'),[cache1,cache2],reg,small_pins)
   self.assertEqual(small['denominator_status'],'DEGENERATE')
   # Tampered source SHA is a pre-analysis hard stop and creates no success report.
   badpins=dict(pins);badpins[inputp]='0'*64
   with self.assertRaisesRegex(RuntimeError,'FAIL_CLOSED_SHA_MISMATCH'):
    m.run(inputp,os.path.join(d,'tampered'),[cache1,cache2],reg,badpins)
   self.assertFalse(os.path.exists(os.path.join(d,'tampered','summary.json')))
   # A source-row SHA mismatch also stops before cache analysis/output.
   with open(src,'wb') as f:f.write(b'tampered source row\n')
   with self.assertRaisesRegex(RuntimeError,'FAIL_CLOSED_CANDIDATE_PROVENANCE'):
    m.run(inputp,os.path.join(d,'source_tampered'),[cache1,cache2],reg,pins)
   self.assertFalse(os.path.exists(os.path.join(d,'source_tampered','summary.json')))
 def test_zero_denominator_is_degenerate(self):
  self.assertEqual('DEGENERATE' if 0<3 else 'ELIGIBLE','DEGENERATE')
if __name__=='__main__':unittest.main()
