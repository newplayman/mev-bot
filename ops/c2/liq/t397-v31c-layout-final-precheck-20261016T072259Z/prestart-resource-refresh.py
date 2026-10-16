from pathlib import Path
import os,json,hashlib,subprocess,time,urllib.request
b=Path('/home/ubuntu/ohio_research/g31c-20261016T070248Z');sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();o={'utc':time.strftime('%FT%TZ',time.gmtime()),'base':str(b),'modes':{x:oct((b/x).stat().st_mode&0o777)for x in ['.','bin','config','runs','logs']},'base_bytes':len(str(b).encode()),'longest_uds_bytes':len(str(b/'runs/20261016T072259Z/nodestate/uds/budget.sock').encode()),'package':{},'configuration_sha256':sha(b/'config/live-shadow.conf'),'run_subdirectories':[x.name for x in (b/'runs').iterdir()]}
for l in (b/'SHA256SUMS').read_text().splitlines():
 h,p=l.split(None,1);o['package'][p.strip()]={'sha256':sha(b/p.strip()),'match':h==sha(b/p.strip())}
o['data']={n:sha(b/'config'/n)for n in ['universe.json','evidence.jsonl','layouts.json']}
for k,a in [('uptime',['uptime']),('memory',['free','-m']),('relay_connections',['ss','-Htn','state','established','( dport = :9642 )']),('newheads_connections',['ss','-Htn','state','established','( dport = :8548 )']),('r4_known_pid',['ps','-p','1665321','-o','pid=,stat=,comm=,pcpu=,rss=,etime='])]:
 r=subprocess.run(a,capture_output=True,text=True);o[k]={'returncode':r.returncode,'stdout':r.stdout,'stderr':r.stderr}
req=[{'jsonrpc':'2.0','id':i,'method':m,'params':p}for i,(m,p)in enumerate([('eth_chainId',[]),('eth_syncing',[]),('eth_getBlockByNumber',['latest',False])],1)]
rb=json.dumps(req,separators=(',',':')).encode();op=urllib.request.build_opener(urllib.request.ProxyHandler({}));t=time.monotonic()
with op.open(urllib.request.Request('http://172.31.20.134:8547',data=rb,headers={'Content-Type':'application/json','User-Agent':'c2-liq-T397-prestart-readonly'}),timeout=10)as f:raw=f.read(1048577)
assert len(raw)<=1048576;res=json.loads(raw);d={x['id']:x for x in res};assert set(d)=={1,2,3};o['rpc_rtt_ms']=(time.monotonic()-t)*1000;o['rpc_request']=req;o['rpc_response']=res;o['head_age_s']=time.time()-int(d[3]['result']['timestamp'],16);o['node_health_pass']=d[1].get('result')=='0x1237'and d[2].get('result')is False and o['head_age_s']<=30;o['key_read']=False;o['submit']=0;o['ws_probe']=False
print(json.dumps(o))
