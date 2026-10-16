from pathlib import Path
import subprocess,json,time,datetime,os
argv=['tmux', 'new-session', '-d', '-s', 'c2liq-g2-stagec-20261016T001948Z', 'env', 'G2_SHADOW_BASE=/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z', 'bash', '/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z/bin/start-live-shadow.sh']
p=subprocess.run(argv,capture_output=True,text=True);time.sleep(2);base=Path("/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z");z={"utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),"argv":argv,"tmux_rc":p.returncode,"stdout":p.stdout,"stderr":p.stderr}
for name in ["run.pid","run.workdir"]:
 q=base/name;z[name]=q.read_text().strip() if q.exists() else None
if z.get("run.pid"):
 z["safe_ps"]=subprocess.run(["ps","-p",z["run.pid"],"-o","pid=,ppid=,stat=,ni=,rss=,comm="],capture_output=True,text=True).stdout
for state in ["established","syn-sent"]:
 q=subprocess.run(["ss","-Htn","state",state,"( dport = :9642 )"],capture_output=True,text=True);z[state]={"rc":q.returncode,"stdout":q.stdout}
z["loadavg"]=os.getloadavg();print(json.dumps(z))
