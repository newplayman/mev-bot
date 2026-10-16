RUN='/home/ubuntu/ohio_research/g31c-20261016T070248Z/runs/20261016T072831Z'
BASE='/home/ubuntu/ohio_research/g31c-20261016T070248Z'
PID=2370921
from pathlib import Path
import json,subprocess,os,sys
arg=json.load(sys.stdin);run=Path(RUN);base=Path(BASE);z={'utc':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),'load1':os.getloadavg()[0],'alive':False,'rss_kb':None,'connections':{},'streams':{},'permanent_stop':(base/'PERMANENT_STOP.flag').exists(),'nodews_permanent_stop':False}
p=subprocess.run(['ps','-p',str(PID),'-o','pid=,stat=,rss=,comm=,pcpu='],capture_output=True,text=True);v=p.stdout.split()
if len(v)>=4:z.update(alive=not v[1].startswith('Z'),rss_kb=int(v[2]),comm=v[3],cpu_percent=float(v[4]) if len(v)>4 else None)
for port in [9642,8548]:
 p=subprocess.run(['ss','-Htn','state','established',f'( dport = :{port} )'],capture_output=True,text=True);z['connections'][str(port)]=len(p.stdout.splitlines()) if p.returncode==0 else None
for name in ['events.jsonl','audits.jsonl','headlag.jsonl','nodestate-events.jsonl','compare.jsonl','rollup.jsonl']:
 p=run/name;off=arg.get(name,0);data=b'';size=0
 if p.exists():
  size=p.stat().st_size
  with p.open('rb') as f:f.seek(off);data=f.read(2097152)
  end=data.rfind(b'\n');data=data[:end+1] if end>=0 else b'';off+=len(data)
 rows=[];errors=0
 for l in data.splitlines():
  try:rows.append(json.loads(l))
  except:errors+=1
 z['streams'][name]={'offset':off,'size':size,'rows':rows,'parse_errors':errors}
q=Path('/home/ubuntu/ohio_research/g2_live_shadow/host-ledger/host-connect-nodews-8548.jsonl')
if q.exists():
 with q.open('rb') as f:
  f.seek(max(0,q.stat().st_size-32768));data=f.read(32768)
 z['nodews_permanent_stop']=b'permanent_stop' in data.lower()
q=run/'summary.json'
if q.exists():
 try:z['summary']=json.loads(q.read_text())
 except:z['summary']='INVALID_JSON'
z['cpu_stat_raw']=Path('/proc/stat').read_text().splitlines()[0]
print(json.dumps(z))
