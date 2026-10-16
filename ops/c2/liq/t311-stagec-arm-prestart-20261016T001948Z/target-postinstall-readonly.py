from pathlib import Path
import subprocess,json,hashlib,os,stat,time,datetime,urllib.request,shutil,struct
base=Path("/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z");z={"utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),"base":str(base),"started":False,"submit_attempts":0,"broadcast_count":0};pkg=[]
for l in (base/"SHA256SUMS").read_text().splitlines():
 h,n=l.split(None,1);n=n.strip().lstrip("*");q=base/n;got=hashlib.sha256(q.read_bytes()).hexdigest();pkg.append({"path":n,"sha256":got,"match":got==h})
z["package_checks"]=pkg;z["sha256sums_sha256"]=hashlib.sha256((base/"SHA256SUMS").read_bytes()).hexdigest()
if not all(x["match"] for x in pkg):raise SystemExit("package hash mismatch")
q=base/"config/live-shadow.conf";fd=os.open(str(q),os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
with os.fdopen(fd,"wb") as f:f.write((base/"config/live-shadow.conf.example").read_bytes())
z["runtime_config_sha256"]=hashlib.sha256(q.read_bytes()).hexdigest()
z["directory_metadata"]={}
for q in [base,base/"runs",base/"logs",Path("/home/ubuntu/ohio_research/g2_live_shadow/host-ledger")]:
 s=q.lstat();z["directory_metadata"][str(q)]={"mode":oct(stat.S_IMODE(s.st_mode)),"uid":s.st_uid,"symlink":stat.S_ISLNK(s.st_mode)}
with (base/"bin/g2-live-shadow").open("rb") as f:header=f.read(64)
z["elf_machine_number"]=int.from_bytes(header[18:20],"little");z["file_type"]=subprocess.run(["file",str(base/"bin/g2-live-shadow")],capture_output=True,text=True).stdout
help_cmd=[str(base/"bin/g2-live-shadow"),"--help"];trace=shutil.which("strace")
if trace:help_cmd=[trace,"-f","-e","trace=network,openat","-o",str(base/"preflight/help.strace"),*help_cmd]
p=subprocess.run(help_cmd,env={"PATH":"/usr/bin:/bin","LANG":"C"},capture_output=True,text=True,timeout=20);z["help"]={"rc":p.returncode,"stdout":p.stdout,"stderr":p.stderr,"traced":bool(trace)}
if trace:
 lines=(base/"preflight/help.strace").read_text().splitlines();z["help"]["network_syscall_lines"]=[l for l in lines if any(w in l for w in ["socket(","connect(","sendto(","sendmsg("])];z["help"]["key_path_open_lines"]=[l for l in lines if "openat(" in l and any(w in l.lower() for w in ["secrets","probe_key","synthetic-test-key"])]
reqs=[{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]},{"jsonrpc":"2.0","id":2,"method":"eth_syncing","params":[]},{"jsonrpc":"2.0","id":3,"method":"eth_getBlockByNumber","params":["latest",False]},{"jsonrpc":"2.0","id":4,"method":"eth_getBalance","params":["0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca","latest"]},{"jsonrpc":"2.0","id":5,"method":"eth_getCode","params":["0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca","latest"]}]
body=json.dumps(reqs,separators=(",",":")).encode();request=urllib.request.Request("http://172.31.20.134:8547",data=body,headers={"Content-Type":"application/json","User-Agent":"c2-liq-stagec-readonly-preflight/1.0"});opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));start=time.monotonic()
with opener.open(request,timeout=5) as resp:raw=resp.read(1048577);status=resp.status
end=time.time();(base/"preflight/rpc-request.json").write_bytes(body);(base/"preflight/rpc-response.json").write_bytes(raw);rows=json.loads(raw);byid={x["id"]:x for x in rows};head=byid[3].get("result",{});age=end-int(head["timestamp"],16);z["rpc"]={"http_status":status,"logical_reads":5,"request_sha256":hashlib.sha256(body).hexdigest(),"response_sha256":hashlib.sha256(raw).hexdigest(),"roundtrip_ms":(time.monotonic()-start)*1000,"chain_id":byid[1].get("result"),"syncing":byid[2].get("result"),"head_number":int(head["number"],16),"head_age_s":age,"errors":{str(i):byid[i]["error"] for i in byid if "error" in byid[i]},"pool_code_bytes":len(byid[5].get("result", "0x")[2:])//2,"batch_response_ids":sorted(byid)}
z["relay_connections"]={}
for state in ["established","syn-sent"]:
 p=subprocess.run(["ss","-Htn","state",state,"( dport = :9642 )"],capture_output=True,text=True);z["relay_connections"][state]={"rc":p.returncode,"stdout":p.stdout,"stderr":p.stderr}
z["R4_safe_ps"]=subprocess.run(["ps","-p","1665321","-o","pid=,stat=,pcpu=,rss=,etime=,comm="],capture_output=True,text=True).stdout;z["loadavg"]=os.getloadavg();z["memory_available_kb"]=next(int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemAvailable:"));z["disk_free_bytes"]=shutil.disk_usage(str(base)).free
z["preflight_ok"]=all(x["match"] for x in pkg) and z["elf_machine_number"]==183 and z["help"]["rc"]==0 and not z["help"].get("network_syscall_lines",[]) and not z["help"].get("key_path_open_lines",[]) and status==200 and byid[1].get("result")=="0x1237" and byid[2].get("result")==False and not z["rpc"]["errors"] and 0<=age<=30 and all(v["rc"]==0 and not v["stdout"].strip() for v in z["relay_connections"].values())
with (base/"preflight/PRESTART-RESULT.json").open("x") as f:json.dump(z,f,indent=2)
print(json.dumps(z))
