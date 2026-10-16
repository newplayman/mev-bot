from pathlib import Path
import subprocess,json,time,datetime,collections,math,os
c=Path(__file__).parent;ssh=['ssh','-i',str(Path.home()/'.ssh/aws-rh.pem'),'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','ubuntu@18.188.1.151'];offsets={};counts=collections.Counter();metrics=collections.defaultdict(lambda:collections.deque(maxlen=40000));cold=collections.Counter();lastreader=0;highload=0;diffstreak=0;pause_since=None;first=True;lastreport=time.time();start=datetime.datetime(2026,10,16,0,26,24,tzinfo=datetime.timezone.utc).timestamp();snapshot=c/'shadow-read-snapshot.py';poll=0
def notify(s):subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',s],stdout=subprocess.DEVNULL)
def numerics(obj,prefix=''):
 if isinstance(obj,dict):
  for k,v in obj.items():
   key=(prefix+'.'+k).strip('.')
   if isinstance(v,(int,float)) and not isinstance(v,bool) and k.endswith('_ns'):metrics[key].append(v/1e6)
   elif isinstance(v,dict):numerics(v,key)
def roll(z):
 def qs(v):
  a=sorted(v);return {'n':len(a),'p50_ms':a[max(0,math.ceil(len(a)*.5)-1)],'p99_ms':a[max(0,math.ceil(len(a)*.99)-1)]} if a else {'n':0,'p50_ms':None,'p99_ms':None}
 return {'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'elapsed_s':time.time()-start,'events':counts['events'],'data_frame_reader_seq_max':lastreader,'outcomes':dict(counts),'stages':{k:qs(v) for k,v in metrics.items()},'cold':dict(cold),'connections':z.get('connections'),'rss_kb':z.get('rss_kb'),'load1':z.get('load1'),'summary':z.get('summary'),'metric_window_note':'first report cumulative; thereafter hourly metric samples max40000/window; outcomes counters cumulative'}
while True:
 payload='import json,sys\narg='+repr(offsets)+'\n'+snapshot.read_text().replace('arg=json.load(sys.stdin);','')
 p=subprocess.run(ssh+['python3','-'],input=payload,text=True,capture_output=True);poll+=1
 if p.returncode:
  with (c/'monitor-ssh-errors.jsonl').open('a') as f:f.write(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rc':p.returncode,'stderr':p.stderr})+'\n')
  if poll%3==0:notify('[ESCALATE] T312影子监护SSH失败，需核已知PID2031668；不自动重连feed/重启进程。')
  time.sleep(20);continue
 z=json.loads(p.stdout);reason=None
 for name,s in z['streams'].items():
  offsets[name]=s['offset']
  for e in s['rows']:
   if name=='events.jsonl':
    counts['events']+=1;counts[e.get('outcome','UNKNOWN')]+=1;lastreader=max(lastreader,e.get('reader_seq',0));numerics(e)
    for k,v in e.get('cold_reads',{}).items():
     if isinstance(v,(int,float)) and not isinstance(v,bool):cold[k]+=v
    if e.get('submit_attempts',0) or e.get('broadcast_count',0):reason='submit_or_broadcast_nonzero'
    paused='node' in (e.get('reason') or '').lower() and any(w in (e.get('reason') or '').lower() for w in ['pause','unhealthy','stale'])
    if paused:pause_since=pause_since or time.time()
    else:pause_since=None
   if name=='audits.jsonl':
    counts['audit_'+str(e.get('audit','UNKNOWN'))]+=1;diffstreak=diffstreak+1 if e.get('audit')=='DIFF' else 0
    if e.get('feed_hash_matches_node_block_hash') is False:reason='audit_hash_mismatch'
    if diffstreak>=3:reason='audit_DIFF_three_consecutive'
 highload=highload+1 if z['load1']>1.8 else 0
 if z.get('permanent_stop'):reason='PERMANENT_STOP'
 if z.get('connections') is not None and z['connections']>1:reason='connections_gt1'
 if z['rss_kb']>1200*1024:reason='rss_gt1200MB'
 if highload>=3:reason='load_gt1.8_three_20s_samples'
 if pause_since and time.time()-pause_since>60:reason='node_pause_gt60s'
 state=roll(z)
 with (c/'monitor-snapshots.jsonl').open('a') as f:f.write(json.dumps(state)+'\n')
 if reason:
  stop='from pathlib import Path; import subprocess; p=subprocess.run(["ps","-p","2031668","-o","comm="],capture_output=True,text=True); assert p.stdout.strip()=="g2-live-shadow"; Path("/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z/runs/20261016T002624Z/STOP").touch(exist_ok=True)'
  q=subprocess.run(ssh+['python3','-'],input=stop,text=True,capture_output=True);(c/'monitor-stop.json').write_text(json.dumps({'reason':reason,'rc':q.returncode,'stderr':q.stderr,'snapshot':state},indent=2));notify('[ESCALATE] T312影子停机条件 '+reason+'，仅对已知PID2031668写本run STOP，rc='+str(q.returncode)+'；不重启、不删flag。原件'+str(c));break
 if (first and time.time()-start>=540) or (not first and time.time()-lastreport>=3600) or not z['alive']:
  tag='FIRST' if first else 'HOURLY';q=c/(tag+'-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json');q.write_text(json.dumps(state,indent=2));notify('[DONE] T312 '+tag+'影子快照 '+str(q)+'；conn='+str(z.get('connections'))+' events='+str(counts['events'])+' dataframeSeq='+str(lastreader)+' RSSKiB='+str(z['rss_kb'])+' load='+str(z['load1'])+'，请核raw/分位/UNKNOWN，不凭监护摘要过闸。');first=False;lastreport=time.time();metrics.clear()
 if not z['alive']:break
 time.sleep(20)
