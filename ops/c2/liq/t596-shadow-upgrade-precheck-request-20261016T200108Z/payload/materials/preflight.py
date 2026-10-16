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
out['expected_matches']=expected;out['all_requested_baseline_matches']=all(expected.values());


b=pathlib.Path('/home/ubuntu/ohio_research/g31e-20261016T200108Z')
out.pop('old_launcher',None)
out['staged_base']=str(b);out['stage']='PREFLIGHT_ONLY_OLD_SHADOW_REMAINS_RUNNING'
assert out['all_requested_baseline_matches'], 'FINANCIAL_OR_KNOWN_PID_BASELINE_CHANGED'
assert len(out['connections'])==2 and {x['remote_port'] for x in out['connections']}=={9642,8548} and all(x['state']=='01' and x['owned_by_known_old'] for x in out['connections']), 'OLD_CONNECTION_OWNERSHIP_CHANGED'
assert len(str(b).encode())<=59 and len(str(b/'runs/20000101T000000Z/nodestate/uds/budget.sock').encode())<=107
out['checksums']=[]
for ln in (b/'SHA256SUMS').read_text().splitlines():
 h,rel=ln.split(None,1);p=b/rel.strip();assert p.is_file() and not p.is_symlink();actual=hashlib.sha256(p.read_bytes()).hexdigest();assert actual==h,(rel,actual,h);out['checksums'].append({'file':rel,'sha256':actual})
for d in [b,b/'bin',b/'config',b/'materials',b/'runs',b/'logs',b/'preflight']:
 assert d.is_dir() and not d.is_symlink() and d.stat().st_uid==os.getuid() and (d.stat().st_mode&0o777)==0o700
out['arch']=subprocess.check_output(['uname','-m'],text=True).strip();assert out['arch']=='aarch64'
out['file']=subprocess.check_output(['file',str(b/'bin/g2-live-shadow')],text=True).strip()
assert 'ARM aarch64' in out['file'] and 'statically linked' in out['file']
assert not (b/'run.pid').exists() and not (b/'run.lock').exists() and not any((b/'runs').iterdir()),'NEW_INSTANCE_ALREADY_USED'
assert not (b/'PERMANENT_STOP.flag').exists() and not pathlib.Path('/home/ubuntu/ohio_research/g31d-20261016T095343Z'+'/PERMANENT_STOP.flag').exists(),'PERMANENT_STOP_REQUIRES_T1'
ledger=pathlib.Path('/home/ubuntu/ohio_research/g2_live_shadow/host-ledger');assert ledger.is_dir() and not ledger.is_symlink() and (ledger.stat().st_mode&0o777)==0o700
out['shared_connection_ledger']={}
for name in ['host-connect.jsonl','host-connect-nodews-8548.jsonl']:
 p=ledger/name;rows=[json.loads(s) for s in p.read_text().splitlines()] if p.exists() else []
 assert not any(x.get('event')=='permanent_stop' or x.get('kind')=='permanent_stop' or x.get('permanent_stop') is True for x in rows)
 out['shared_connection_ledger'][name]={'rows':len(rows),'sha256':hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None,'read_only':True}
assert os.getloadavg()[0]<1.8
assert int(next(x.split()[1] for x in pathlib.Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:')))*1024>=2*1024**3
out['disk_free_bytes']=__import__('shutil').disk_usage(b).free;assert out['disk_free_bytes']>=5*1024**3
trace=b/'preflight/help-strace.txt';assert not trace.exists()
a=['strace','-f','-e','trace=network,openat','-e','inject=socket:error=EPERM','-e','inject=connect:error=EPERM','-o',str(trace),str(b/'bin/g2-live-shadow'),'--help']
r=subprocess.run(a,capture_output=True,text=True,env={'PATH':'/usr/bin:/bin','LANG':'C'},timeout=15)
(b/'preflight/help.stdout').open('x').write(r.stdout);(b/'preflight/help.stderr').open('x').write(r.stderr)
t=trace.read_text();out['help_rc']=r.returncode;out['help_network_lines']=[s for s in t.splitlines() if any(w in s for w in ('socket(','connect(','sendto(','sendmsg('))];out['key_open_lines']=[s for s in t.splitlines() if 'openat(' in s and any(w in s.lower() for w in ('/secrets/','probe_key','keystore'))]
assert r.returncode==0 and not out['help_network_lines'] and not out['key_open_lines']
out['four_inputs']={'universe.json': '8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e', 'layouts.json': 'a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832', 'observation_allowlist.json': 'c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff', 'evidence.jsonl': '9e8b2dfa350048573cf1d484d633a6be98b31ef13af9989e850447cd91e3944a'};assert all(hashlib.sha256((b/'config'/n).read_bytes()).hexdigest()==h for n,h in out['four_inputs'].items())
out['conf_sha256']=hashlib.sha256((b/'config/live-shadow.conf').read_bytes()).hexdigest();assert out['conf_sha256']=='4d03fb9cdd9f324b91caa2231d45e88a6ad9c561523627fc2a37efe9150af270'
out['key_read']=False;out['live_config_changed']=False;out['production_ledger_changed']=False;out['wallet_lock_taken']=False;out['shadow_started_or_stopped']=False;out['submit']=0
out['layout_recheck']='T1I/T1J independently accepted layouts; original universe/evidence/layout hashes unchanged; no schema/search/layout modifications in two source files'
out['verdict']='PASS_PREFLIGHT_ONLY_SEPARATE_CUTOVER_APPROVAL_REQUIRED'
(b/'preflight/result.json').open('x').write(json.dumps(out,ensure_ascii=False,indent=2)+'\n');print(json.dumps(out,ensure_ascii=False,indent=2))
