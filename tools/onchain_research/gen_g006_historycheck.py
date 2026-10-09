import json,time,datetime,urllib.request,urllib.error
from eth_utils import keccak
from eth_abi import encode,decode
URL='https://eth.drpc.org'; MULTI='0xca11bde05977b3631167028862be2a173976ca11'; BASE=26154254
ADDR=['0x9F983115741D0F7F2EAE07831415057AD3de34d2','0xD08d519D6e91575C4e7AE1e49bd54da369521c0e','0xecE51FE8f29a514441fB5D414faD449482eAA3c1']; FUN=['primaryPrice()','backupPrice()','getDeviation()','isChallenged()','isPrimary()','challengeExpiresAt()','deviationThreshold()']
def post(obj):
 q=urllib.request.Request(URL,data=json.dumps(obj).encode(),headers={'Content-Type':'application/json','User-Agent':'Mozilla/5.0 g006-readonly-research'})
 try:
  with urllib.request.urlopen(q,timeout=30) as r:return {'http_status':r.status,'body':json.loads(r.read())}
 except Exception as e:return {'error':type(e).__name__+': '+str(e)}
allrows=[];rid=1;last=0
for label,secs in [('1h',3600),('1d',86400),('1w',604800)]:
 block=BASE-round(secs/12)
 for kind in ['header','calls']:
  wait=max(0,4.2-(time.monotonic()-last));time.sleep(wait)
  if kind=='header': req={'jsonrpc':'2.0','id':rid,'method':'eth_getBlockByNumber','params':[hex(block),False]};r=post(req)
  else:
   calls=[];meta=[]
   for a in ADDR:
    for f in FUN:
     data='0x'+keccak(text=f)[:4].hex();calls.append((a,False,bytes.fromhex(data[2:])));meta.append((a,f))
   data='0x'+(keccak(text='aggregate3((address,bool,bytes)[])')[:4]+encode(['(address,bool,bytes)[]'],[calls])).hex()
   req={'jsonrpc':'2.0','id':rid,'method':'eth_call','params':[{'to':MULTI,'data':data},hex(block)]};r=post(req)
  last=time.monotonic(); row={'label':label,'seconds_ago':secs,'target_block':block,'kind':kind,'request':req,'response':r}
  if kind=='header' and 'body' in r:
   h=r['body'].get('result');row['actual_timestamp']=int(h['timestamp'],16) if h else None;row['actual_hash']=h.get('hash') if h else None
  if kind=='calls' and 'body' in r and 'result' in r['body']:
   try:
    vals=decode(['(bool,bytes)[]'],bytes.fromhex(r['body']['result'][2:]))[0];d=[]
    for (a,f),(ok,b) in zip(meta,vals):
     typ='bool' if f in ['isChallenged()','isPrimary()'] else 'uint256';v=decode([typ],b)[0];d.append({'address':a,'function':f,'ok':ok,'value':bool(v) if typ=='bool' else int(v)})
    row['decoded']=d
   except Exception as e:row['decode_error']=str(e)
  allrows.append(row);rid+=1
out={'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'base_block':BASE,'base_utc':'2026-10-09T10:28:23Z','endpoint':URL,'results':allrows}
p='/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/history.json';json.dump(out,open(p,'w'),indent=2)
for x in allrows:
 print(x['label'],x['kind'],'block',x['target_block'],'timestamp',x.get('actual_timestamp'),'error',x.get('response',{}).get('error'), 'rpc_error',x.get('response',{}).get('body',{}).get('error'))
 if x.get('decoded'):
  for a in ADDR:
   d={z['function']:z['value'] for z in x['decoded'] if z['address'].lower()==a.lower()};p1=d.get('primaryPrice()');b=d.get('backupPrice()');print(a,'dev_pct',abs(p1-b)/b*100 if p1 is not None and b else None,'challenged',d.get('isChallenged()'),'threshold_pct',d.get('deviationThreshold()/',d.get('deviationThreshold()'))/1e16 if d else None)
