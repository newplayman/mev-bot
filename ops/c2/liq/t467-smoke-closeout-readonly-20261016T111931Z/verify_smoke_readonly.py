"""Read-only independent smoke closeout. No signer, lock, or ledger mutation."""
from pathlib import Path
import argparse,hashlib,json,re,sys,time,urllib.request
URL='http://172.31.20.134:8547'
EOA='0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a'
CONTRACT='0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe'
NATIVE_SHA='25c5a577c7b45b20990cbc6540af9e2912468682836b2b7cf41bf37cc703c302'
LEDGER=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl')
def number(x):
 if type(x) is int:return x
 if isinstance(x,str) and re.fullmatch('0x[0-9a-fA-F]+',x):return int(x,16)
 raise ValueError('NUMBER_UNKNOWN')
def need(value,reason):
 if not value:raise ValueError(reason)
def analyze(d):
 receipt,tx,state=d['receipt'],d['tx'],d['state'];fee=number(receipt['gasUsed'])*number(receipt['effectiveGasPrice'])
 need(number(d['chain'])==4663 and d['syncing'] is False,'NODE_CHAIN_OR_SYNC_UNKNOWN')
 need(receipt['transactionHash'].lower()==d['tx_hash'].lower()==tx['hash'].lower(),'TX_HASH_MISMATCH')
 need(receipt['blockHash'].lower()==d['block']['hash'].lower()==tx['blockHash'].lower(),'NONCANONICAL')
 need(number(receipt['blockNumber'])==number(d['block']['number'])==number(tx['blockNumber']),'BLOCK_NUMBER_MISMATCH')
 need(number(d['head'])-number(receipt['blockNumber'])>=15,'CONFIRMATIONS_BELOW_15')
 need(tx['from'].lower()==EOA and tx['to'].lower()==CONTRACT and number(tx['nonce'])==319 and number(tx['value'])==0,'SMOKE_TX_SHAPE')
 need(number(receipt['status'])==0 and receipt.get('logs')==[],'NOT_EXPECTED_EMPTY_REVERT')
 need(number(d['nonce_latest'])==number(d['nonce_pending'])==320,'NONCE_NOT_EXACTLY_PLUS_ONE')
 need(d['balance_before']-number(d['balance_after'])==fee and 0<fee<=30000000000000,'BALANCE_FEE_MISMATCH')
 reserves=[e for e in d['events'] if e.get('event')=='reserve' and e.get('nonce')==319]
 need(len(reserves)>=1,'RESERVE_MISSING');rid=reserves[-1]['reservation_id']
 settles=[e for e in d['events'] if e.get('event')=='settle' and e.get('reservation_id')==rid]
 need(len(settles)==1 and settles[0].get('tx_hash','').lower()==d['tx_hash'].lower() and settles[0].get('actual_fee_wei')==fee,'LEDGER_SETTLEMENT_PENDING_OR_MISMATCH')
 need(not state['unknown'] and not state['pending_reservations'] and state['next_nonce']==320,'LEDGER_NOT_TERMINAL')
 need(state['envelope_spent_wei']==70145101650000+fee,'CUMULATIVE_CARRY_MISMATCH')
 return {'state':'PASS','tx_hash':d['tx_hash'],'receipt_block':number(receipt['blockNumber']),'canonical_depth':number(d['head'])-number(receipt['blockNumber']),'fee_wei':fee,'gas_used':number(receipt['gasUsed']),'effective_gas_price_wei':number(receipt['effectiveGasPrice']),'gas_used_for_l1':number(receipt['gasUsedForL1']) if receipt.get('gasUsedForL1') is not None else 'UNKNOWN_NOT_IN_RECEIPT','balance_delta_wei':d['balance_before']-number(d['balance_after']),'nonce_after':320,'reservation_id':rid,'envelope_spent_wei':state['envelope_spent_wei']}
def main():
 a=argparse.ArgumentParser();a.add_argument('--tx-hash',required=True);a.add_argument('--balance-before',type=int,required=True);a.add_argument('--module-root',type=Path,required=True);a.add_argument('--out',type=Path,required=True);v=a.parse_args();need(bool(re.fullmatch('0x[0-9a-fA-F]{64}',v.tx_hash)),'TX_HASH_INVALID');v.out.mkdir(mode=0o700,parents=True,exist_ok=False);calls=0
 def save(name,obj):
  with (v.out/name).open('x') as f:json.dump(obj,f,sort_keys=True,indent=2)
 def rpc(method,params):
  nonlocal calls
  need(method in {'eth_chainId','eth_syncing','eth_getTransactionReceipt','eth_getTransactionByHash','eth_getBlockByNumber','eth_blockNumber','eth_getBalance','eth_getTransactionCount'},'RPC_NOT_READONLY');calls+=1;need(calls<=10,'READ_LIMIT');time.sleep(.5)
  req={'jsonrpc':'2.0','id':calls,'method':method,'params':params};r=urllib.request.Request(URL,data=json.dumps(req).encode(),headers={'Content-Type':'application/json','User-Agent':'c2-liq-smoke-closeout-readonly/1.0'},method='POST')
  with urllib.request.urlopen(r,timeout=5) as h:need(h.status==200,'HTTP_NOT_200');raw=h.read(1048577);need(len(raw)<=1048576,'RESPONSE_CAP')
  obj=json.loads(raw);need(obj.get('id')==calls and not obj.get('error'),'RPC_ID_OR_ERROR');result=obj.get('result');need(result is not None,'RPC_RESULT_PENDING_OR_UNKNOWN')
  # Onchain tx signatures are deliberately excluded from disk too.
  public=result if method!='eth_getTransactionByHash' else {k:result.get(k) for k in ['hash','from','to','nonce','value','blockNumber','blockHash','transactionIndex']}
  save('rpc-%02d.json'%calls,{'request':req,'response_sha256':hashlib.sha256(raw).hexdigest(),'public_result':public});return public
 try:
  sys.dont_write_bytecode=True;need(hashlib.sha256((v.module_root/'native_wei.py').read_bytes()).hexdigest()==NATIVE_SHA,'NATIVE_SHA');sys.path.insert(0,str(v.module_root));import native_wei as nw
  before=LEDGER.read_bytes();events,state=nw.NativeWeiLedger(LEDGER)._load(allow_pending=True)
  d={'tx_hash':v.tx_hash,'balance_before':v.balance_before,'events':events,'state':state,'chain':rpc('eth_chainId',[]),'syncing':rpc('eth_syncing',[])}
  head=rpc('eth_getBlockByNumber',['latest',False]);need(0<=time.time()-number(head['timestamp'])<=30,'NODE_HEAD_AGE_OVER_30S')
  d['receipt']=rpc('eth_getTransactionReceipt',[v.tx_hash]);d['tx']=rpc('eth_getTransactionByHash',[v.tx_hash]);d['block']=rpc('eth_getBlockByNumber',[d['receipt']['blockNumber'],False]);d['head']=head['number'];d['balance_after']=rpc('eth_getBalance',[EOA,'latest']);d['nonce_latest']=rpc('eth_getTransactionCount',[EOA,'latest']);d['nonce_pending']=rpc('eth_getTransactionCount',[EOA,'pending'])
  need(LEDGER.read_bytes()==before,'LEDGER_CHANGED_DURING_READ');result=analyze(d);result.update(ledger_sha256=hashlib.sha256(before).hexdigest(),ledger_lines=len(before.splitlines()),rpc_count=calls,production_lock=False,key_read=False,sign=False,send=False,ledger_written=False);save('RESULT.json',result);print(json.dumps(result));return 0
 except Exception as e:
  result={'state':'PENDING_OR_UNKNOWN','reason':type(e).__name__+':'+str(e),'rpc_count':calls,'production_lock':False,'key_read':False,'sign':False,'send':False,'ledger_written':False};save('RESULT.json',result);print(json.dumps(result));return 2
if __name__=='__main__':raise SystemExit(main())
