import json,os,hashlib,subprocess,time,urllib.request,datetime,pathlib,socket
out={'captured_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'host':socket.gethostname(),'production_mutations':False,'key_read':False}
p=pathlib.Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl');b=p.read_bytes();out['ledger']={'path':str(p),'lines':len(b.splitlines()),'sha256':hashlib.sha256(b).hexdigest()}
out['known_pids']={}
for pid in (2463797,3696337):
 d=pathlib.Path('/proc')/str(pid); x={'exists':d.exists()}
 if d.exists():
  x['status']={s.split(':',1)[0]:s.split(':',1)[1].strip() for s in (d/'status').read_text().splitlines() if s.split(':',1)[0] in ('Name','State','Pid','PPid','VmRSS','VmHWM','Threads')}
  x['exe']=os.readlink(d/'exe');x['stat_start_ticks']=(d/'stat').read_text().split(') ',1)[1].split()[19]
  x['socket_inodes']=[]
  for f in (d/'fd').iterdir():
   try:
    v=os.readlink(f)
    if v.startswith('socket:['):x['socket_inodes'].append(v[8:-1])
   except (FileNotFoundError,PermissionError):pass
 out['known_pids'][str(pid)]=x
out['connections']=[]
for name in ('tcp','tcp6'):
 for ln in pathlib.Path('/proc/net/'+name).read_text().splitlines()[1:]:
  f=ln.split();remote=f[2];port=int(remote.split(':')[-1],16)
  if port in (9642,8548):out['connections'].append({'table':name,'remote_hex':remote,'local_hex':f[1],'remote_port':port,'state':f[3],'inode':f[9],'owned_by_known_old':f[9] in out['known_pids']['2463797'].get('socket_inodes',[])})
out['loadavg']=pathlib.Path('/proc/loadavg').read_text().strip();out['meminfo']={k:v for k,v in (ln.split(':',1) for ln in pathlib.Path('/proc/meminfo').read_text().splitlines()) if k in ('MemAvailable','MemTotal')}
out['rpc']=[]
url='http://172.31.20.134:8547';eoa='0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a'
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*a,**kw):raise RuntimeError('REDIRECT_FORBIDDEN')
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
for i,(m,pa) in enumerate([('eth_getBlockByNumber',['latest',False]),('eth_getTransactionCount',[eoa,'latest']),('eth_getTransactionCount',[eoa,'pending']),('eth_getBalance',[eoa,'latest'])],1):
 if i>1:time.sleep(.55)
 req={'jsonrpc':'2.0','id':i,'method':m,'params':pa};t=time.monotonic();r=opener.open(urllib.request.Request(url,data=json.dumps(req,separators=(',',':')).encode(),headers={'Content-Type':'application/json','User-Agent':'c2liq-t596-readonly/1.0'}),timeout=8);raw=r.read(1048576);resp=json.loads(raw);out['rpc'].append({'request':req,'response':resp,'http_status':r.status,'response_sha256':hashlib.sha256(raw).hexdigest(),'elapsed_ms':(time.monotonic()-t)*1000})
 if i==1:
  out['head_age_seconds']=time.time()-int(resp['result']['timestamp'],16)
  if out['head_age_seconds']>30:raise RuntimeError('NODE_AGE_OVER30_PAUSE')
base=pathlib.Path('/home/ubuntu/ohio_research/g31d-20261016T095343Z')
out['old_launcher']={'path':str(base/'bin/start-live-shadow.sh'),'sha256':hashlib.sha256((base/'bin/start-live-shadow.sh').read_bytes()).hexdigest(),'text':(base/'bin/start-live-shadow.sh').read_text()}
out['old_config']={'path':str(base/'config/live-shadow.conf'),'exists':(base/'config/live-shadow.conf').exists()}
if (base/'config/live-shadow.conf').exists():out['old_config']['sha256']=hashlib.sha256((base/'config/live-shadow.conf').read_bytes()).hexdigest()
expected={'ledger':out['ledger']['lines']==11 and out['ledger']['sha256']=='b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a','pids':all(x['exists'] for x in out['known_pids'].values()),'nonce_latest':int(out['rpc'][1]['response']['result'],16)==320,'nonce_pending':int(out['rpc'][2]['response']['result'],16)==320,'balance':int(out['rpc'][3]['response']['result'],16)==1797424455911195}
out['expected_matches']=expected;out['all_requested_baseline_matches']=all(expected.values());print(json.dumps(out,ensure_ascii=False,indent=2))
