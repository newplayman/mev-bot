from pathlib import Path
import json,hashlib,copy
from eth_abi import decode
P=Path(__file__).resolve().parent
sha=lambda b:hashlib.sha256(b).hexdigest()
index=json.loads((P/'REQUEST-INDEX.json').read_text())
original=json.loads((P/'originals/source143-original-final-eth_call-request.json').read_text())
tx,tag=original['params'];data=bytes.fromhex(tx['data'][2:])
def check_trace(q):
 assert set(q)=={'jsonrpc','id','method','params'} and q['jsonrpc']=='2.0' and q['method']=='debug_traceCall'
 assert len(q['params'])==3
 assert q['params'][0]==tx and q['params'][1]==tag
 opt=q['params'][2]
 assert set(opt)=={'tracer','timeout','tracerConfig'} and opt['tracer']=='callTracer' and opt['timeout']=='5s'
 assert opt['tracerConfig']=={'onlyTopCall':False,'withLog':False}
 assert sha(bytes.fromhex(q['params'][0]['data'][2:]))==index['final_data_sha256']
 assert q['params'][0]['from']==index['from'] and q['params'][0]['to']==index['to'] and q['params'][0]['value']=='0x0'
 plan=decode(['((uint8,address,bytes,address,address,bool,uint160,uint256)[],address,uint256,uint256,uint256,uint256)'],bytes.fromhex(q['params'][0]['data'][2:])[4:])[0]
 assert len(plan[0])==3 and all(l[0]==3 for l in plan[0])
 assert plan[3]==int(index['minProfit'])==36598387595494 and plan[4]==1792167181 and plan[5]==90211082
 return True
assert index['phase']=='PREPARED_NOT_EXECUTED' and index['network_execute_authorized'] is False
assert index['endpoint']=='http://192.168.3.111:8547' and index['rps']<=5
assert index['originals_carry']=={'logical':6282,'raw_seq':5659,'payload_bytes':3571161}
assert index['planned_new_logical']==len(index['requests'])==27<=index['max_new_logical']==32
assert index['planned_total_logical_end']==6282+27 and index['maximum_total_logical_end']==6282+32<=25000
assert [q['id'] for q in index['requests']]==list(range(6283,6310))
allowed={'eth_chainId','eth_syncing','eth_getBlockByNumber','eth_getCode','eth_getStorageAt','debug_traceCall'}
for e in index['requests']:
 raw=(P/e['path']).read_bytes();assert sha(raw)==e['sha256'];q=json.loads(raw);assert q['id']==e['id'] and q['method']==e['method'] in allowed
 assert not q['method'].startswith('eth_send')
 if q['method'] in {'eth_getCode','eth_getStorageAt'}:assert q['params'][-1]==tag
 if q['method']=='eth_getBlockByNumber':assert q['params'] in ([tag,False],['latest',False])
 if q['method']=='debug_traceCall':check_trace(q)
q=json.loads((P/index['trace_request']['path']).read_text());check_trace(q)
negative=[]
for name,mut in [
 ('state_override_4th_param',lambda d:d['params'].append({})),
 ('override_inside_trace_options',lambda d:d['params'][2].update(stateOverrides={})),
 ('Nminus1',lambda d:d['params'].__setitem__(1,hex(int(tag,16)-1))),
 ('latest_state',lambda d:d['params'].__setitem__(1,'latest')),
 ('wrong_owner',lambda d:d['params'][0].update({'from':'0x'+'1'*40})),
 ('wrong_executor',lambda d:d['params'][0].update({'to':'0x'+'2'*40})),
 ('nonzero_value',lambda d:d['params'][0].update(value='0x1')),
 ('alter_final_bytes',lambda d:d['params'][0].update(data=d['params'][0]['data'][:-1]+('0' if d['params'][0]['data'][-1]!='0' else '1'))),
 ('only_top_call_hides_statics',lambda d:d['params'][2]['tracerConfig'].update(onlyTopCall=True)),
 ('wrong_method_eth_sendTransaction',lambda d:d.update(method='eth_sendTransaction'))]:
 t=copy.deepcopy(q);mut(t)
 try:check_trace(t)
 except (AssertionError,ValueError):negative.append({'name':name,'rejected':True})
 else:raise AssertionError('NEGATIVE_WAS_ACCEPTED '+name)
print(json.dumps({'status':'PASS_OFFLINE_ARGUMENTS_ONLY','request_bodies':27,'trace_request_sha256':index['trace_request']['sha256'],'original_final_data_sha256':sha(data),'minProfit_unchanged':36598387595494,'calldata_bytes':len(data),'request_original_tx_exact':True,'original_N':int(tag,16),'no_override':True,'negative_rejected':negative,'new_rpc':0,'production_actions':0},ensure_ascii=False,indent=2))
