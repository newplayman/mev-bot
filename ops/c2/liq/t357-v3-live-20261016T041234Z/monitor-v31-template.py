from pathlib import Path
import json,subprocess,time,datetime,collections,math,os
c=Path(__file__).parent;run=json.loads((c/'RUN.json').read_text());off={};counts=collections.Counter();metrics=collections.defaultdict(lambda:collections.deque(maxlen=50000));audit=collections.deque();diffstreak=0;lastreport=time.time();first=False;highload=0;pause=None;nodews_reported=False;errors=0;full_unreliable=set()
ssh=['ssh','-i',str(Path.home()/'.ssh/aws-rh.pem'),'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=10','ubuntu@18.188.1.151']
(c/'monitor.pid').open('x').write(str(os.getpid())+'\n')
def notify(msg):subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',msg],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def quant(k):
 a=sorted(metrics[k]);n=len(a)
 return {'n':n,**{f'p{p}_ms':a[max(0,math.ceil(n*p/100)-1)] if n else None for p in [50,90,99]}}
def add(k,v):
 if isinstance(v,(int,float)) and not isinstance(v,bool):metrics[k].append(v/1e6)
def stop(reason,snapshot):
 code='from pathlib import Path;import subprocess; p=subprocess.run(["ps","-p",'+repr(str(run['pid']))+',"-o","comm="],capture_output=True,text=True);assert p.stdout.strip()=="g2-live-shadow";Path('+repr(run['workdir']+'/STOP')+').touch(exist_ok=True)'
 q=subprocess.run(ssh+['python3 -'],input=code,text=True,capture_output=True,timeout=20)
 record={'reason':reason,'stop_rc':q.returncode,'stderr':q.stderr,'snapshot':snapshot,'no_restart':True}
 with (c/'stops.jsonl').open('a') as f:f.write(json.dumps(record)+'\n')
 notify('[ESCALATE] T357 v3影子命中 '+reason+'，仅本run STOP rc='+str(q.returncode)+'；不重启。原件'+str(c))
while True:
 try:
  code=(c/'read-snapshot.py').read_text().replace('arg=json.load(sys.stdin);','arg='+repr(off)+';')
  p=subprocess.run(ssh+['python3 -'],input=code,text=True,capture_output=True,timeout=25)
  if p.returncode:raise RuntimeError('SSH rc='+str(p.returncode)+' '+p.stderr[:300])
  z=json.loads(p.stdout);errors=0
 except Exception as e:
  errors+=1
  with(c/'errors.jsonl').open('a')as f:f.write(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'error':str(e)})+'\n')
  if errors==3:notify('[ESCALATE] T357 v3监护连续3次SSH失败，仅报已知PID'+str(run['pid'])+'，不重启/不开feed。')
  time.sleep(20);continue
 reason=None;now=time.time()
 for name,s in z['streams'].items():
  off[name]=s['offset'];counts['parse_errors']+=s['parse_errors']
  for e in s['rows']:
   if name in ['events.jsonl','nodestate-events.jsonl']:
    scope='full' if name=='events.jsonl' else 'node';counts[scope+'_events']+=1;counts[scope+'_outcome:'+str(e.get('outcome','UNKNOWN'))]+=1;counts[scope+'_reason:'+str(e.get('reason','UNKNOWN'))]+=1
    if e.get('submit_attempts') is None or e.get('broadcast_count') is None:counts['submission_counter_missing']+=1
    if e.get('submit_attempts',0) or e.get('broadcast_count',0):reason='submit_or_broadcast_nonzero'
    if scope=='node':
     add('nodestate_batch_rtt',e.get('batch_rtt_ns'));add('head_to_batch_done',e.get('head_recv_to_batch_done_ns'))
     if e.get('end_mono_ns') is not None and e.get('head_recv_mono_ns') is not None:add('nodestate_head_to_end',e['end_mono_ns']-e['head_recv_mono_ns'])
    else:
     add('fullexec_recv_to_end',e.get('recv_to_end_ns'));cold=e.get('cold_reads',{}).get('reads');add('full_cold_recv_to_end' if cold else 'full_warm_recv_to_end',e.get('recv_to_end_ns'))
     if isinstance(e.get('queue_dropped_total'),int):counts['queue_dropped_total_max']=max(counts['queue_dropped_total_max'],e['queue_dropped_total'])
     paused=any(w in str(e.get('reason','')).lower() for w in ['node_unhealthy','node_paused','node_pause','node_stale'])
     pause=(pause or now) if paused else None
   elif name=='headlag.jsonl':
    kind=str(e.get('kind'));counts['headlag_'+kind]+=1;counts['headlag_number_check:'+str(e.get('number_check'))]+=1
    if kind=='PAIRED' and isinstance(e.get('head_minus_feed_ns'),int):add('feed_to_newheads',e['head_minus_feed_ns'])
    else:counts['headlag_unknown_or_unpaired']+=1
   elif name=='compare.jsonl':
    counts['compare_class:'+str(e.get('class'))]+=1;add('nodestate_vs_full_end_lead',e.get('nodestate_decision_lead_ns'));add('both_candidate_lead',e.get('both_cycle_candidate_lead_ns'));add('both_would_lead',e.get('both_would_send_lead_ns'))
   elif name=='audits.jsonl':
    val=str(e.get('audit'));counts['audit_'+val]+=1;audit.append((now,val));diffstreak=diffstreak+1 if val=='DIFF' else 0
    if val=='DIFF':
     with(c/'diffs.jsonl').open('a')as f:f.write(json.dumps({'observed_utc':z['utc'],'audit':e})+'\n')
    if e.get('feed_hash_matches_node_block_hash') is False:full_unreliable.add('audit_hash_mismatch')
    if diffstreak>=3:full_unreliable.add('audit_DIFF_three_consecutive')
 while audit and audit[0][0]<now-3600:audit.popleft()
 valid=sum(v in ['MATCH','DIFF'] for _,v in audit);diff=sum(v=='DIFF' for _,v in audit);caught=all(s['offset']>=s['size'] for s in z['streams'].values())
 highload=highload+1 if z['load1']>1.8 else 0
 if z['permanent_stop']:reason='PERMANENT_STOP'
 if any(isinstance(v,int) and v>1 for v in z['connections'].values()):reason='connection_count_gt1'
 if z['rss_kb'] is not None and z['rss_kb']>1200*1024:reason='RSS_gt1200MB'
 if highload>=3:reason='load_gt1.8_three_20s_samples'
 if pause and now-pause>60:reason='node_pause_gt60s'
 if caught and valid and diff/valid>0.02:full_unreliable.add('audit_DIFF_rolling_hour_gt2pct')
 if z['nodews_permanent_stop'] and not nodews_reported:
  nodews_reported=True;notify('[ESCALATE] T357 8548 nodews永久停已记账，仅nodestate由冻结程序停，fullexec继续；不重启nodews。原件'+str(c))
 state={'utc':z['utc'],'pid':run['pid'],'alive':z['alive'],'elapsed_s':now-run['start_epoch'],'connections':z['connections'],'rss_kb':z['rss_kb'],'load1':z['load1'],'counts':dict(counts),'metrics':{k:quant(k) for k in metrics},'audit_rolling_hour':{'valid_MATCH_or_DIFF_n':valid,'diff':diff,'fraction':diff/valid if valid else None,'unknown_cumulative':counts['audit_UNKNOWN'],'time_source':'monitor receipt time; ingestion caught-up guard for rate stop'},'fullexec_unreliable_reasons':sorted(full_unreliable),'sample_caught_up':caught,'offsets':off.copy(),'file_sizes':{n:s['size'] for n,s in z['streams'].items()},'nodews_permanent_stop':z['nodews_permanent_stop'],'summary':z.get('summary'),'universe_pools':2,'would_send_per_day':'NOT_EVALUATED','quantile_scope':'last <=50000 values per metric; first snapshot cumulative since run start, later capped sample; no stub network zeros','headlag_scope':'same-process monotonic hash-paired; number_check breakdown separate; not official-sequencer latency','lead_scope':'all completion lead includes NEITHER/fail-closed; both_candidate/both_would separate, null when n=0'}
 with(c/'snapshots.jsonl').open('a')as f:f.write(json.dumps(state)+'\n')
 if reason and z['alive']:stop(reason,state);break
 if (not first and caught and now-run['start_epoch']>=120) or (first and now-lastreport>=3600) or not z['alive']:
  tag='FIRST' if not first else 'HOURLY';q=c/(tag+'-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json');q.open('x').write(json.dumps(state,indent=2)+'\n');first=True;lastreport=now
  notify(('[DONE]' if z['alive'] else '[ESCALATE]')+' T357 '+tag+' v3首报/小时快照 '+str(q)+'；9642/8548='+str(z['connections'])+'，2池不评估would/天，请核UNKNOWN与NEITHER分层。')
 if not z['alive']:break
 time.sleep(20 if caught else 0.2)
