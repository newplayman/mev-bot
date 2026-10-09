import json,time,datetime,urllib.request,urllib.error,sys
from decimal import Decimal, getcontext
getcontext().prec=60
from eth_utils import keccak
from eth_abi import encode,decode
import sys
URL='https://eth.drpc.org'; MULTI='0xca11bde05977b3631167028862be2a173976ca11'; BASE=26154311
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
    by={a.lower():{z['function']:z['value'] for z in d if z['address'].lower()==a.lower()} for a in ADDR}
    basis={'0x9f983115741d0f7f2eae07831415057ad3de34d2':'backupPrice','0xd08d519d6e91575c4e7ae1e49bd54da369521c0e':'backupPrice','0xece51fe8f29a514441fb5d414fad449482eaa3c1':'arithmeticMean(primaryPrice,backupPrice)'}
    row['deviation_metrics']=[]
    for a in ADDR:
     z=by[a.lower()];p1=z['primaryPrice()'];b1=z['backupPrice()'];dd=Decimal(z['getDeviation()'])*100/Decimal(10**18);bb=basis[a.lower()]
     row['deviation_metrics'].append({'address':a,'onchain_getDeviation_percent':str(dd),'source_denominator':bb,'backup_denominator_percent':str(Decimal(abs(p1-b1))*100/Decimal(b1)) if b1 else None,'midpoint_denominator_percent':str(Decimal(abs(p1-b1))*200/Decimal(p1+b1)) if p1+b1 else '0','is_challenged':z['isChallenged()'],'threshold_percent':str(Decimal(z['deviationThreshold()'])/Decimal(10**16))})
   except Exception as e:row['decode_error']=str(e)
  allrows.append(row);rid+=1
out={'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'base_block':BASE,'base_utc':'2026-10-09T10:39:47Z','endpoint':URL,'results':allrows}
p=sys.argv[1] if len(sys.argv)>1 else '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/history_rerun.json';json.dump(out,open(p,'w'),indent=2)
for x in allrows:
 print(x['label'],x['kind'],'block',x['target_block'],'timestamp',x.get('actual_timestamp'),'error',x.get('response',{}).get('error'), 'rpc_error',x.get('response',{}).get('body',{}).get('error'))
 if x.get('decoded'):
  for m in x.get('deviation_metrics',[]):print(m['address'],'onchain_getDeviation_pct',m['onchain_getDeviation_percent'],'denominator',m['source_denominator'],'backup_pct',m['backup_denominator_percent'],'midpoint_pct',m['midpoint_denominator_percent'],'challenged',m['is_challenged'],'threshold_pct',m['threshold_percent'])
