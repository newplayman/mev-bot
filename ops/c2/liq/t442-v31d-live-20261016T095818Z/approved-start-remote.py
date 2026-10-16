BASE='/home/ubuntu/ohio_research/g31d-20261016T095343Z'
ARGV=['tmux', 'new-session', '-d', '-s', 'c2liq-g31d-20261016T095343Z', 'env', 'G2_SHADOW_BASE=/home/ubuntu/ohio_research/g31d-20261016T095343Z', 'bash', '/home/ubuntu/ohio_research/g31d-20261016T095343Z/bin/start-live-shadow.sh']
from pathlib import Path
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
