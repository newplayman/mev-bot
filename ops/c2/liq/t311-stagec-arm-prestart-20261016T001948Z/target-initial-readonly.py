from pathlib import Path
import platform,os,json,subprocess,time,shutil,datetime,stat
z={"utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),"machine":platform.machine(),"uid":os.getuid(),"cpus":os.cpu_count(),"loadavg":os.getloadavg(),"meminfo":{}}
for l in Path("/proc/meminfo").read_text().splitlines():
 if l.split(":")[0] in ["MemTotal","MemAvailable","SwapTotal","SwapFree"]:z["meminfo"][l.split(":")[0]]=l.split(":")[1].strip()
z["disk_free_bytes"]=shutil.disk_usage("/home/ubuntu").free
z["R4_safe_ps"]=subprocess.run(["ps","-p","1665321","-o","pid=,ppid=,stat=,pcpu=,pmem=,rss=,etime=,comm="],capture_output=True,text=True).stdout
z["relay_connections"]={}
for state in ["established","syn-sent"]:
 p=subprocess.run(["ss","-Htn","state",state,"( dport = :9642 )"],capture_output=True,text=True);z["relay_connections"][state]={"rc":p.returncode,"stdout":p.stdout,"stderr":p.stderr}
z["known_paths"]={}
for s in ["/home/ubuntu/ohio_research","/home/ubuntu/ohio_research/g2_live_shadow","/home/ubuntu/ohio_research/g2_live_shadow/host-ledger"]:
 p=Path(s)
 if p.exists():
  q=p.lstat();z["known_paths"][s]={"exists":True,"mode":oct(stat.S_IMODE(q.st_mode)),"uid":q.st_uid,"symlink":stat.S_ISLNK(q.st_mode)}
 else:z["known_paths"][s]={"exists":False}
q=Path("/home/ubuntu/ohio_research/g2_live_shadow/host-ledger/host-connect.jsonl")
if q.exists():z["ledger_tail"]=q.read_text().splitlines()[-8:]
z["tmux_available"]=shutil.which("tmux") is not None
print(json.dumps(z))
