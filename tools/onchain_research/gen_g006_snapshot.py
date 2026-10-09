#!/usr/bin/env python3
"""Pinned-block, read-only Ethereum MODT snapshot through Multicall3."""
import json,time,datetime,urllib.request,hashlib,sys
from eth_utils import keccak
from eth_abi import encode,decode
ENDPOINT='https://eth.drpc.org'; MULTICALL='0xca11bde05977b3631167028862be2a173976ca11'
ORACLES=['0x9F983115741D0F7F2EAE07831415057AD3de34d2','0xD08d519D6e91575C4e7AE1e49bd54da369521c0e','0xecE51FE8f29a514441fB5D414faD449482eAA3c1']
FUNCS=['primaryPrice()','backupPrice()','getDeviation()','isChallenged()','isPrimary()','isBackup()','primaryOracle()','backupOracle()','challengeExpiresAt()','challengeTimelockDuration()','healingExpiresAt()','healingTimelockDuration()','deviationThreshold()','isDeviant()','canAcceptChallenge()','canAcceptHealing()','currentOracle()','price()']
def post(obj):
 q=urllib.request.Request(ENDPOINT,data=json.dumps(obj).encode(),headers={'Content-Type':'application/json','User-Agent':'Mozilla/5.0 g006-readonly-research'})
 with urllib.request.urlopen(q,timeout=30) as r:return json.loads(r.read())
def utc():return datetime.datetime.now(datetime.timezone.utc).isoformat()
start=utc(); nreq={'jsonrpc':'2.0','id':1,'method':'eth_blockNumber','params':[]}; nr=post(nreq); bn=int(nr['result'],16); time.sleep(4.2); tag=hex(bn)
calls=[];meta=[]
for a in ORACLES:
 for f in FUNCS:
  data='0x'+keccak(text=f)[:4].hex();calls.append((a,False,bytes.fromhex(data[2:])));meta.append((a,f,data))
calldata='0x'+(keccak(text='aggregate3((address,bool,bytes)[])')[:4]+encode(['(address,bool,bytes)[]'],[calls])).hex()
req={'jsonrpc':'2.0','id':2,'method':'eth_call','params':[{'to':MULTICALL,'data':calldata},tag]};resp=post(req)
if 'error' in resp:raise RuntimeError(resp['error'])
outs=decode(['(bool,bytes)[]'],bytes.fromhex(resp['result'][2:]))[0];decoded=[];raw=[]
for (a,f,d),(ok,b) in zip(meta,outs):
 raw.append({'address':a,'function':f,'to':a,'data':d,'success':ok,'result':'0x'+b.hex()})
 if not ok:continue
 typ='address' if f.endswith('Oracle()') or f=='currentOracle()' else ('bool' if f in ['isChallenged()','isPrimary()','isBackup()','isDeviant()','canAcceptChallenge()','canAcceptHealing()'] else 'uint256')
 v=decode([typ],b)[0]
 decoded.append({'address':a,'function':f,'value':(v if typ=='address' else int(v) if typ=='uint256' else bool(v))})
by={}
for x in decoded:by.setdefault(x['address'].lower(),{})[x['function']]=x['value']
summary=[]
for a in ORACLES:
 d=by[a.lower()];p=d['primaryPrice()'];b=d['backupPrice()'];dev=d['getDeviation()']/1e18
 summary.append({'address':a,'primary_raw':p,'backup_raw':b,'getDeviation_fraction':dev,'deviation_percent_backup_denominator':dev*100,'direction':'primary_above_backup' if p>b else 'primary_below_backup' if p<b else 'equal','is_challenged':d['isChallenged()'],'is_primary':d['isPrimary()'],'is_backup':d['isBackup()'],'challenge_expires_at':d['challengeExpiresAt()'],'challenge_timelock_seconds':d['challengeTimelockDuration()'],'healing_expires_at':d['healingExpiresAt()'],'healing_timelock_seconds':d['healingTimelockDuration()'],'threshold_fraction':d['deviationThreshold()']/1e18,'is_deviant':d['isDeviant()'],'can_accept_challenge':d['canAcceptChallenge()'],'can_accept_healing':d['canAcceptHealing()'],'primary_oracle':d['primaryOracle()'],'backup_oracle':d['backupOracle()'],'current_oracle':d['currentOracle()'],'effective_price_raw':d['price()']})
# Read block header in same pinned single HTTP request after 4s wait.
time.sleep(4.2); breq={'jsonrpc':'2.0','id':3,'method':'eth_getBlockByNumber','params':[tag,False]};br=post(breq);h=br['result']
obj={'created_utc_start':start,'created_utc_end':utc(),'chain_id':1,'endpoint':ENDPOINT,'multicall3':MULTICALL,'block_number':bn,'block_tag':tag,'block_timestamp':int(h['timestamp'],16),'block_utc':datetime.datetime.fromtimestamp(int(h['timestamp'],16),datetime.timezone.utc).isoformat(),'block_hash':h['hash'],'block_number_request':nreq,'block_number_response':nr,'multicall_request':req,'multicall_response':resp,'raw_calls':raw,'summary':summary,'timestamp_request':breq,'timestamp_response':br}
out=sys.argv[1] if len(sys.argv)>1 else '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/snapshot.json'
with open(out,'w') as f:json.dump(obj,f,indent=2)
print(out);print('block',bn,obj['block_utc'],obj['block_hash'])
for x in summary:print(x['address'],'deviation_pct',x['deviation_percent_backup_denominator'],'direction',x['direction'],'challenged',x['is_challenged'],'primary',x['is_primary'],'expires',x['challenge_expires_at'],'threshold_pct',x['threshold_fraction']*100)
print('sha256',hashlib.sha256(open(out,'rb').read()).hexdigest())
