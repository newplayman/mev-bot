BASE='/home/ubuntu/ohio_research/g2-live-shadow-v3-20261016T035837Z'
ARGV=['tmux', 'new-session', '-d', '-s', 'c2liq-g2-v3-20261016T035837Z', 'env', 'G2_SHADOW_BASE=/home/ubuntu/ohio_research/g2-live-shadow-v3-20261016T035837Z', 'bash', '/home/ubuntu/ohio_research/g2-live-shadow-v3-20261016T035837Z/bin/start-live-shadow.sh']
from pathlib import Path
import subprocess,json,time,datetime,hashlib,os
base=Path(BASE)
for line in (base/'SHA256SUMS').read_text().splitlines():
 h,rel=line.split(maxsplit=1);assert hashlib.sha256((base/rel).read_bytes()).hexdigest()==h
for state in ['established','syn-sent']:
 c=subprocess.run(['ss','-Htn','state',state,'( dport = :9642 )'],capture_output=True,text=True);assert c.returncode==0 and not c.stdout.strip(), 'relay already occupied'
assert not (base/'PERMANENT_STOP.flag').exists()
assert not (base/'run.pid').exists(), 'never re-start an existing run'
assert subprocess.run(['tmux','has-session','-t',ARGV[4]],capture_output=True).returncode!=0
p=subprocess.run(ARGV,capture_output=True,text=True)
time.sleep(2)
z={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'argv':ARGV,'tmux_rc':p.returncode,'stdout':p.stdout,'stderr':p.stderr,'base':str(base),'loadavg':os.getloadavg()}
for name in ['run.pid','run.workdir']:
 f=base/name;z[name]=f.read_text().strip() if f.exists() else None
if z['run.pid']:
 z['safe_ps']=subprocess.run(['ps','-p',z['run.pid'],'-o','pid=,ppid=,stat=,ni=,rss=,comm='],capture_output=True,text=True).stdout
for port in [9642,8548]:
 p=subprocess.run(['ss','-Htn','state','established',f'( dport = :{port} )'],capture_output=True,text=True);z['connections_'+str(port)]={'rc':p.returncode,'count':len(p.stdout.splitlines()),'stdout':p.stdout}
print(json.dumps(z))
