from pathlib import Path
import json,hashlib,base64,time,datetime,sys,socket,urllib.request,urllib.error
sys.path.insert(0,'/data2/liq-m3-four-gates-20261016T003232Z')
import rpc_pacer
root=Path('/data2/liq-g2-stagec-stopped-20261016T011709Z');out=root/'triple-block-raw';out.mkdir(mode=0o700);seq=0
allowed_connect=socket.socket.connect
def connect(s,a):
 if a!=('127.0.0.1',8547):raise RuntimeError('network destination denied')
 return allowed_connect(s,a)
socket.socket.connect=connect
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*a,**k):raise RuntimeError('redirect denied')
client=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
def rpc(method,params):
 global seq
 seq+=1;rpc_pacer.claim('T324-triple-readonly')
 q={'jsonrpc':'2.0','id':seq,'method':method,'params':params};b=json.dumps(q,separators=(',',':')).encode();t=time.time_ns();mono=time.monotonic_ns();req=urllib.request.Request('http://127.0.0.1:8547',data=b,headers={'Content-Type':'application/json','User-Agent':'c2-liq-T324-readonly'})
 with client.open(req,timeout=15)as r:raw=r.read(16*1024*1024+1)
 if len(raw)>16*1024*1024:raise RuntimeError('response cap')
 (out/(str(seq).zfill(3)+'.request.json')).open('xb').write(b);(out/(str(seq).zfill(3)+'.response.json')).open('xb').write(raw)
 z=json.loads(raw);rec={'id':seq,'method':method,'request_sha':hashlib.sha256(b).hexdigest(),'response_sha':hashlib.sha256(raw).hexdigest(),'utc_before_ns':t,'mono_before_ns':mono,'mono_after_ns':time.monotonic_ns()}
 with(out/'rpc-ledger.jsonl').open('a')as f:f.write(json.dumps(rec)+'\n')
 if z.get('id')!=seq or 'error'in z:raise RuntimeError('RPC error/id mismatch retained')
 return z['result']
assert rpc('eth_chainId',[])=='0x1237'
assert rpc('eth_syncing',[]) is False
h=rpc('eth_getBlockByNumber',['latest',False]);assert time.time()-int(h['timestamp'],16)<=30
triple=json.loads((root/'derived/three-consecutive.json').read_text());contexts={v['audit']['block']:v for v in triple['contexts']};tracked={'0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca','0x8803c117ccae7b5146297876c2a25df135141c4d'};table=[]
for N,x in contexts.items():
 b=rpc('eth_getBlockByNumber',[hex(N),True]);assert b['hash'].lower()==x['event']['block_hash'].lower();rs=rpc('eth_getBlockReceipts',[hex(N)]);byhash={r['transactionHash']:r for r in rs};txs=[]
 for i,t in enumerate(b['transactions']):
  r=byhash.get(t['hash'],{});pools=sorted({v['address'].lower()for v in r.get('logs',[])if v.get('address','').lower()in tracked});txs.append({'index':int(t.get('transactionIndex',hex(i)),16),'tx_hash':t['hash'],'type':t.get('type'),'from':t.get('from'),'to':t.get('to'),'status':r.get('status'),'gasUsed':r.get('gasUsed'),'tracked_pool_log_emitters':pools})
 table.append({'N':N,'hash':b['hash'],'parentHash':b['parentHash'],'timestamp':b['timestamp'],'feed_n_txs':x['event'].get('n_txs'),'node_transaction_count':len(txs),'transactions':txs,'root_cause_status':'UNDETERMINED_original_author_to_trace; log emitters are context not causation'})
(out/'THREE-BLOCK-TX-INVENTORY.json').open('x').write(json.dumps(table,indent=2));m={p.name:hashlib.sha256(p.read_bytes()).hexdigest()for p in out.iterdir()if p.is_file()};(out/'MANIFEST.json').open('x').write(json.dumps(m,indent=2));print(json.dumps({'root':str(out),'rpc_logical':seq,'blocks':[(x['N'],x['node_transaction_count'])for x in table],'data_validated_with_feed_hash':True}))
