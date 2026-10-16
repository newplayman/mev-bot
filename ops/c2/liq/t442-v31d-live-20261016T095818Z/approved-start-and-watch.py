from pathlib import Path
import json, subprocess, time, datetime, hashlib, shlex

r = Path(__file__).resolve().parent
pre = Path('ops/c2/liq/t440-v31d-live-precheck-20261016T095343Z').resolve()
raw = (pre/'PREPARED-START-COMMAND.json').read_bytes()
assert hashlib.sha256(raw).hexdigest() == '4889306bd521ad8a8bd2c60ea00e7cdf59281360fb1aaad708f47776764848d6'
prepared = json.loads(raw)
base = prepared['base']
ssh = ['ssh','-i',str(Path('~/.ssh/aws-rh.pem').expanduser()),'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','ubuntu@18.188.1.151']
code = "BASE="+repr(base)+"\nARGV="+repr(prepared['argv'])+"\n"+'''from pathlib import Path
import json,subprocess,time,datetime,hashlib,os
b=Path(BASE)
assert hashlib.sha256((b/'SHA256SUMS').read_bytes()).hexdigest()=='12661501e82bc97a9b1940f395cca4fa053ebdf0edec3f74efb2d30f1ec1f263'
assert hashlib.sha256((b/'config/live-shadow.conf').read_bytes()).hexdigest()=='232f88fac4f71129a1e94596c9796b8851a235c3aa1232d9d32ce0ba64c15125'
for line in (b/'SHA256SUMS').read_text().splitlines():
 h,n=line.split(None,1);assert hashlib.sha256((b/n.strip()).read_bytes()).hexdigest()==h
assert not (b/'run.pid').exists() and not (b/'PERMANENT_STOP.flag').exists()
assert os.getloadavg()[0]<1.8
for port in [9642,8548]:
 for state in ['established','syn-sent']:
  p=subprocess.run(['ss','-Htn','state',state,f'( dport = :{port} )'],capture_output=True,text=True);assert p.returncode==0 and not p.stdout.strip()
assert subprocess.run(['tmux','has-session','-t',ARGV[4]],capture_output=True).returncode!=0
start=time.time();utc=datetime.datetime.now(datetime.timezone.utc).isoformat()
p=subprocess.run(ARGV,capture_output=True,text=True)
time.sleep(2)
z={'utc':utc,'start_epoch':start,'argv':ARGV,'tmux_rc':p.returncode,'stdout':p.stdout,'stderr':p.stderr,'base':BASE,'load1':os.getloadavg()[0]}
z['pid']=(b/'run.pid').read_text().strip() if (b/'run.pid').exists() else None
z['workdir']=(b/'run.workdir').read_text().strip() if (b/'run.workdir').exists() else None
if z['pid']:z['safe_ps']=subprocess.run(['ps','-p',z['pid'],'-o','pid=,ppid=,stat=,ni=,rss=,comm='],capture_output=True,text=True).stdout
for port in [9642,8548]:
 p=subprocess.run(['ss','-Htn','state','established',f'( dport = :{port} )'],capture_output=True,text=True);z['connections_'+str(port)]=len(p.stdout.splitlines()) if p.returncode==0 else None
print(json.dumps(z))
'''
(r/'approved-start-remote.py').open('x').write(code)
p = subprocess.run(ssh+['python3 -'],input=code,text=True,capture_output=True,timeout=30)
for n,d in [('actual-start.stdout',p.stdout),('actual-start.stderr',p.stderr),('actual-start.exit',str(p.returncode))]: (r/n).open('x').write(d)
assert p.returncode == 0, p.stderr
z = json.loads(p.stdout)
(r/'START.json').open('x').write(json.dumps(z,indent=2)+'\n')
assert z['tmux_rc'] == 0 and z['pid'] and z['workdir'] and 'g2-live-shadow' in z['safe_ps'], z
run={'pid':int(z['pid']),'workdir':z['workdir'],'start_epoch':z['start_epoch'],'base':base,'utc':z['utc']}
(r/'RUN.json').open('x').write(json.dumps(run,indent=2)+'\n')
old=Path('ops/c2/liq/t398-v31c-live-20261016T072825Z')
snapshot=(old/'read-snapshot.py').read_text().replace("RUN='/home/ubuntu/ohio_research/g31c-20261016T070248Z/runs/20261016T072831Z'",'RUN='+repr(run['workdir'])).replace("BASE='/home/ubuntu/ohio_research/g31c-20261016T070248Z'",'BASE='+repr(base)).replace('PID=2370921','PID='+str(run['pid']))
(r/'read-snapshot.py').open('x').write(snapshot)
monitor=(old/'monitor.py').read_text().replace('T398','T442').replace('v31c','v31d')
monitor=monitor.replace("ssh=['ssh'", "rss_points=[];rss_reported=False;last_rss=-1000\nssh=['ssh'")
needle="reason=None;now=time.time()"
replacement='''reason=None;now=time.time()
 elapsed=now-run['start_epoch']
 if elapsed-last_rss>=19 and z['rss_kb'] is not None:
  last_rss=elapsed;point={'elapsed_s':elapsed,'utc':z['utc'],'rss_mib':z['rss_kb']/1024,'load1':z['load1']};rss_points.append(point)
  with(c/'RSS-SAMPLES-20S.jsonl').open('a')as f:f.write(json.dumps(point)+'\\n')
 if not rss_reported and elapsed>=600:
  rss_reported=True;pts=[p for p in rss_points if p['elapsed_s']<=elapsed];n=len(pts)
  xm=sum(p['elapsed_s'] for p in pts)/n if n else 0;ym=sum(p['rss_mib'] for p in pts)/n if n else 0
  den=sum((p['elapsed_s']-xm)**2 for p in pts);slope=60*sum((p['elapsed_s']-xm)*(p['rss_mib']-ym) for p in pts)/den if den else None
  rr={'run':run,'observed_utc':z['utc'],'sample_n':n,'sampling':'20s target; actual elapsed seconds retained','first':pts[0] if n else None,'last':pts[-1] if n else None,'min_mib':min(p['rss_mib'] for p in pts) if n else None,'max_mib':max(p['rss_mib'] for p in pts) if n else None,'ols_mib_per_min':slope,'architecture':'actual aarch64 static-musl mimalloc','alive':z['alive'],'load1':z['load1']}
  (c/'FIRST10MIN-RSS.json').open('x').write(json.dumps(rr,indent=2)+'\\n')
  notify('[ESCALATE] T442 v31d首10min RSS实测 n='+str(n)+' OLS='+str(round(slope,4) if slope is not None else None)+' MiB/min；首末='+str(pts[0]['rss_mib'] if n else None)+'→'+str(pts[-1]['rss_mib'] if n else None)+'MiB；原件'+str(c/'FIRST10MIN-RSS.json'))'''
assert needle in monitor
monitor=monitor.replace(needle,replacement)
monitor=monitor.replace("if isinstance(ss.get('candidates_found'),int):", "if isinstance(ss.get('cycles_tax_blocked'),int):counts[scope+'_cycles_tax_blocked']+=ss['cycles_tax_blocked']\n    if isinstance(ss.get('candidates_found'),int):")
monitor=monitor.replace("if not first_would:", "with(c/'WOULD-SEND-RESEARCH-ONLY.jsonl').open('a')as f:f.write(json.dumps({'observed_utc':z['utc'],'stream':name,'event':e})+'\\n')\n     if not first_would:")
(r/'monitor.py').open('x').write(monitor)
compile(monitor,str(r/'monitor.py'),'exec')
with (r/'monitor.log').open('xb') as log:
    p=subprocess.Popen(['python3','-B',str(r/'monitor.py')],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
(r/'MONITOR-START.json').open('x').write(json.dumps({'pid':p.pid,'scope':'local readonly known-PID watcher; STOP only current shadow run on approved conditions','no_restart':True},indent=2)+'\n')
guard=(old/'monitor-guard.py').read_text().replace('pid=89566','pid='+str(p.pid)).replace('T398','T442').replace('v31c','v31d').replace('89566',str(p.pid)).replace('2370921',str(run['pid']))
(r/'monitor-guard.py').open('x').write(guard)
with(r/'monitor-guard.log').open('xb')as log:
    g=subprocess.Popen(['python3','-B',str(r/'monitor-guard.py')],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
(r/'MONITOR-GUARD-START.json').open('x').write(json.dumps({'pid':g.pid,'watched_monitor_pid':p.pid},indent=2)+'\n')
print(json.dumps({'start':z,'monitor_pid':p.pid,'guard_pid':g.pid},indent=2))
