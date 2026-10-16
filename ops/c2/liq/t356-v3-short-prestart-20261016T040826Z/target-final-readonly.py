NEW_BASE='/home/ubuntu/ohio_research/g3-20261016T040826Z'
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
import urllib.request,hashlib
payload=json.dumps([{"jsonrpc":"2.0","id":1,"method":"eth_syncing","params":[]},{"jsonrpc":"2.0","id":2,"method":"eth_getBlockByNumber","params":["latest",False]},{"jsonrpc":"2.0","id":3,"method":"eth_chainId","params":[]}],separators=(",",":")).encode()
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
t0=time.monotonic_ns()
try:
 with opener.open(urllib.request.Request("http://172.31.20.134:8547",data=payload,headers={"Content-Type":"application/json","User-Agent":"c2-liq-shadow-v3-readonly-preflight"}),timeout=5) as rr:body=rr.read(262145);status=rr.status
 z["node_rpc"]={"request":payload.decode(),"response":body.decode(),"http_status":status,"rtt_ns":time.monotonic_ns()-t0,"request_sha256":hashlib.sha256(payload).hexdigest(),"response_sha256":hashlib.sha256(body).hexdigest()}
except Exception as e:z["node_rpc"]={"error":type(e).__name__+":"+str(e)}
z["old_shadow_safe_ps"]=subprocess.run(["ps","-p","2031668","-o","pid=,stat=,comm="],capture_output=True,text=True).stdout
z["old_stop_flag_exists"]=Path("/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z/runs/20261016T002624Z/STOP").exists()
z["strace_available"]=shutil.which("strace") is not None
z["new_target_exists"]=Path(NEW_BASE).exists()

new=Path(NEW_BASE);z['new_install_dirs']=[]
for p in [new]+[new/n for n in ['bin','config','runs','logs','preflight']]:
 q=p.lstat();assert q.st_uid==os.getuid() and not stat.S_ISLNK(q.st_mode)
 if stat.S_IMODE(q.st_mode)!=0o700:os.chmod(p,0o700)
 z['new_install_dirs'].append({'path':str(p),'mode':oct(stat.S_IMODE(p.stat().st_mode))})
failed=Path('/home/ubuntu/ohio_research/g2-live-shadow-v3-20261016T035837Z')
z['failed_run']={'safe_ps':subprocess.run(['ps','-p','2214551','-o','pid=,stat=,rss=,comm='],capture_output=True,text=True).stdout,'permanent_stop':(failed/'PERMANENT_STOP.flag').exists(),'logs':{},'data_files':[]}
for p in (failed/'logs').iterdir():
 if p.is_file():z['failed_run']['logs'][p.name]=p.read_text(errors='replace')[-4096:]
run=failed/'runs/20261016T040613Z'
for p in run.rglob('*'):
 if p.is_file():z['failed_run']['data_files'].append({'path':str(p.relative_to(run)),'bytes':p.stat().st_size})
# Count existing sockets from the local connection table, never probe any port.
p=subprocess.run(['ss','-Htn','state','established','( dport = :8548 )'],capture_output=True,text=True);z['nodews_existing_readonly_count']=len(p.stdout.splitlines())
z['nodews_probe_performed']=False
print(json.dumps(z))

