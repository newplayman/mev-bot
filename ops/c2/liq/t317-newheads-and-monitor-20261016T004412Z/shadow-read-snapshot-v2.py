from pathlib import Path
import json,os,subprocess,sys
arg=json.load(sys.stdin);base=Path("/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z");wd=base/"runs/20261016T002624Z";z={"load1":os.getloadavg()[0],"rss_kb":0,"alive":False,"permanent_stop":(base/"PERMANENT_STOP.flag").exists(),"streams":{}}
p=subprocess.run(["ps","-p","2031668","-o","pid=,stat=,rss=,comm="],capture_output=True,text=True);v=p.stdout.split()
if len(v)>=4:z.update(alive=not v[1].startswith("Z"),rss_kb=int(v[2]),comm=v[3])
p=subprocess.run(["ss","-Htn","state","established","( dport = :9642 )"],capture_output=True,text=True);z["connections"]=len(p.stdout.strip().splitlines()) if p.returncode==0 else None
for name in ["events.jsonl","audits.jsonl","rollup.jsonl"]:
 q=wd/name;off=arg.get(name,0);rows=[]
 if q.exists():
  with q.open("rb") as f:
   f.seek(off);data=f.read(2097152);end=data.rfind(b"\n");data=data[:end+1] if end>=0 else b"";off+=len(data)
  for line in data.splitlines():
   try:rows.append(json.loads(line))
   except Exception:pass
 z["streams"][name]={"offset":off,"rows":rows,"size":q.stat().st_size if q.exists() else 0}
q=wd/"summary.json"
if q.exists():z["summary"]=json.loads(q.read_text())
print(json.dumps(z))
