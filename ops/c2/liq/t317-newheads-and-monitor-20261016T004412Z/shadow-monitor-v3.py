from pathlib import Path
import subprocess,json,time,datetime,collections,math,os
c=Path(__file__).parent;ssh=['ssh','-i',str(Path.home()/'.ssh/aws-rh.pem'),'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','ubuntu@18.188.1.151'];offsets={};counts=collections.Counter();metrics=collections.defaultdict(lambda:collections.deque(maxlen=40000));cold=collections.Counter();lastreader=0;highload=0;diffstreak=0;pause_since=None;first=False;lastreport=datetime.datetime(2026,10,16,0,26,24,tzinfo=datetime.timezone.utc).timestamp();start=datetime.datetime(2026,10,16,0,26,24,tzinfo=datetime.timezone.utc).timestamp();snapshot=c/'shadow-read-snapshot-v2.py';poll=0; audit_window=collections.deque(); seq_times={}; seq_context={}; scoped=collections.defaultdict(lambda:collections.deque(maxlen=50000)); sampler_caught_up=False; monitor_started=time.time();pending_audits=[]
(c/'monitor-v3.pid').open('x').write(str(os.getpid()))
def notify(s):subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',s],stdout=subprocess.DEVNULL)
def numerics(obj,prefix=''):
 if isinstance(obj,dict):
  for k,v in obj.items():
   key=(prefix+'.'+k).strip('.')
   if isinstance(v,(int,float)) and not isinstance(v,bool) and k.endswith('_ns') and k not in ('recv_mono_ns','recv_wall_ns'):metrics[key].append(v/1e6)
   elif isinstance(v,dict):numerics(v,key)
def event_clock(e):
 try:return e['recv_wall_ns']/1e9
 except Exception:return time.time()
def scope_metrics(e):
 t=event_clock(e); reason=(e.get('reason') or '').lower()
 scope='initial_or_resync_unknown' if e.get('outcome')=='UNKNOWN' else ('cold_read' if e.get('cold_reads',{}).get('reads',0)>0 else 'warm_no_cold_read')
 for k,v in e.items():
  if k.endswith('_ns') and k not in ('recv_wall_ns','recv_mono_ns') and isinstance(v,(int,float)) and not isinstance(v,bool):scoped[scope+'.'+k].append((t,v/1e6))
def roll(z):
 def qs(v):
  a=sorted(v);return {'n':len(a),'p50_ms':a[max(0,math.ceil(len(a)*.5)-1)],'p99_ms':a[max(0,math.ceil(len(a)*.99)-1)]} if a else {'n':0,'p50_ms':None,'p99_ms':None}
 now=time.time()
 for v in scoped.values():
  while v and v[0][0]<now-3600:v.popleft()
 while audit_window and audit_window[0][0]<now-3600:audit_window.popleft()
 a_n=len(audit_window);a_diff=sum(x[1] for x in audit_window)
 return {'rolling_hour_audits':{'n':a_n,'diff':a_diff,'fraction':a_diff/a_n if a_n else None,'threshold':0.02,'window_seconds_observed':min(3600,now-start),'time_source':'matched event recv_wall_ns; unmatched ingestion time explicit in DIFF attribution'},'latency_groups':{k:qs([x[1] for x in v]) for k,v in scoped.items()},'queue_dropped':z.get('summary',{}).get('queue',{}).get('dropped') if isinstance(z.get('summary'),dict) else None,'drop_note':'UNKNOWN until frozen binary summary/rollup exposes exact counter; no absent-field zero','cold_note':'cold ns contains probes+fetch; not isolated RPC RTT','utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'elapsed_s':time.time()-start,'events':counts['events'],'data_frame_reader_seq_max':lastreader,'outcomes':dict(counts),'stages':{k:qs(v) for k,v in metrics.items()},'cold':dict(cold),'connections':z.get('connections'),'rss_kb':z.get('rss_kb'),'load1':z.get('load1'),'summary':z.get('summary'),'metric_window_note':'latency_groups are event-timestamp rolling hour by cold-read category; stages legacy sample counters; outcomes cumulative since startup replay'}
while True:
 payload='import json,sys\narg='+repr(offsets)+'\n'+snapshot.read_text().replace('arg=json.load(sys.stdin);','')
 p=subprocess.run(ssh+['python3','-'],input=payload,text=True,capture_output=True);poll+=1
 if p.returncode:
  with (c/'monitor-v3-ssh-errors.jsonl').open('a') as f:f.write(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rc':p.returncode,'stderr':p.stderr})+'\n')
  if poll%3==0:notify('[ESCALATE] T312影子监护SSH失败，需核已知PID2031668；不自动重连feed/重启进程。')
  time.sleep(20);continue
 z=json.loads(p.stdout);reason=None
 for name,s in z['streams'].items():
  offsets[name]=s['offset']
  rows=s['rows']
  if name=='audits.jsonl':
   pending_audits.extend(rows);rows=[a for a in pending_audits if a.get('seq') in seq_times or z['streams']['events.jsonl']['offset']>=z['streams']['events.jsonl']['size']];pending_audits=[a for a in pending_audits if a not in rows]
  for e in rows:
   if name=='events.jsonl':
    scope_metrics(e);seq_times[e.get('feed_seq')]=event_clock(e);seq_context[e.get('feed_seq')]={k:e.get(k) for k in ('outcome','reason','reader_seq','cold_reads','t_wall','block_hash')};counts['events']+=1;counts[e.get('outcome','UNKNOWN')]+=1;lastreader=max(lastreader,e.get('reader_seq',0));numerics(e)
    for k,v in e.get('cold_reads',{}).items():
     if isinstance(v,(int,float)) and not isinstance(v,bool):cold[k]+=v
    if e.get('submit_attempts',0) or e.get('broadcast_count',0):reason='submit_or_broadcast_nonzero'
    paused='node' in (e.get('reason') or '').lower() and any(w in (e.get('reason') or '').lower() for w in ['pause','unhealthy','stale'])
    if paused:pause_since=pause_since or time.time()
    else:pause_since=None
   if name=='audits.jsonl':
    at=seq_times.get(e.get('seq'),time.time());audit_window.append((at,e.get('audit')=='DIFF'));
    if e.get('audit')=='DIFF':
     with (c/'monitor-v3-diff-attribution.jsonl').open('a') as f:f.write(json.dumps({'observed_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'event_clock_matched':e.get('seq') in seq_times,'audit':e,'event_context':seq_context.get(e.get('seq')),'root_cause':'UNKNOWN_pending_per_event_analysis; slot differences preserved, no inferred mechanism'})+'\n')
    counts['audit_'+str(e.get('audit','UNKNOWN'))]+=1;diffstreak=diffstreak+1 if e.get('audit')=='DIFF' else 0
    if e.get('feed_hash_matches_node_block_hash') is False:reason='audit_hash_mismatch'
    if diffstreak>=3:reason='audit_DIFF_three_consecutive'
 sampler_caught_up=all(v['offset']>=v['size'] for v in z['streams'].values()) and not pending_audits
 highload=highload+1 if z['load1']>1.8 else 0
 if z.get('permanent_stop'):reason='PERMANENT_STOP'
 if z.get('connections') is not None and z['connections']>1:reason='connections_gt1'
 if z['rss_kb']>1200*1024:reason='rss_gt1200MB'
 if highload>=3:reason='load_gt1.8_three_20s_samples'
 if pause_since and time.time()-pause_since>60:reason='node_pause_gt60s'
 state=roll(z)
 if sampler_caught_up and state['rolling_hour_audits']['n'] and state['rolling_hour_audits']['fraction']>0.02:reason='audit_DIFF_rolling_hour_gt2pct'
 with (c/'monitor-v3-snapshots.jsonl').open('a') as f:f.write(json.dumps(state)+'\n')
 if reason:
  stop='from pathlib import Path; import subprocess; p=subprocess.run(["ps","-p","2031668","-o","comm="],capture_output=True,text=True); assert p.stdout.strip()=="g2-live-shadow"; Path("/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z/runs/20261016T002624Z/STOP").touch(exist_ok=True)'
  q=subprocess.run(ssh+['python3','-'],input=stop,text=True,capture_output=True);(c/'monitor-v3-stop.json').write_text(json.dumps({'reason':reason,'rc':q.returncode,'stderr':q.stderr,'snapshot':state},indent=2));notify('[ESCALATE] T312影子停机条件 '+reason+'，仅对已知PID2031668写本run STOP，rc='+str(q.returncode)+'；不重启、不删flag。原件'+str(c));break
 if (first and time.time()-start>=540) or (not first and time.time()-lastreport>=3600) or not z['alive']:
  tag='V3-FIRST' if first else 'V3-HOURLY';q=c/(tag+'-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json');q.write_text(json.dumps(state,indent=2));notify('[DONE] T312 '+tag+'影子快照 '+str(q)+'；conn='+str(z.get('connections'))+' events='+str(counts['events'])+' dataframeSeq='+str(lastreader)+' RSSKiB='+str(z['rss_kb'])+' load='+str(z['load1'])+'，请核raw/分位/UNKNOWN，不凭监护摘要过闸。');first=False;lastreport=time.time();metrics.clear()
 if not z['alive']:break
 time.sleep(20 if sampler_caught_up else 0.2)
