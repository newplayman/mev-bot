from pathlib import Path
import datetime,time,json,subprocess,os,signal,re
r=Path(__file__).resolve().parent
c=json.loads((r/'CONFIG.json').read_text())
e=dict(os.environ,T2_ART=c['root'])
not_before=datetime.datetime.fromisoformat(c['not_before_utc'])
while datetime.datetime.now(datetime.timezone.utc)<not_before:
 time.sleep(min(30,max(.01,(not_before-datetime.datetime.now(datetime.timezone.utc)).total_seconds())))
for i in range(c['max_probes']):
 now=datetime.datetime.now(datetime.timezone.utc)
 target=now.replace(minute=0,second=0,microsecond=0)+datetime.timedelta(hours=1)
 while datetime.datetime.now(datetime.timezone.utc)<target:
  time.sleep(min(30,max(.01,(target-datetime.datetime.now(datetime.timezone.utc)).total_seconds())))
 started=datetime.datetime.now(datetime.timezone.utc)
 p=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model',c['model'],'--print',c['prompt']],cwd=r,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True,text=True)
 timeout=False
 try:out,_=p.communicate(timeout=8)
 except subprocess.TimeoutExpired:
  timeout=True;os.killpg(p.pid,signal.SIGTERM)
  try:out,_=p.communicate(timeout=.5)
  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);out,_=p.communicate(timeout=.5)
 end=datetime.datetime.now(datetime.timezone.utc)
 recovered=p.returncode==0 and not timeout and re.search(r'\bOK\b',out) is not None and not re.search(r'AGY_ERROR|RESOURCE_EXHAUSTED|quota reached|429',out,re.I)
 row={'started_utc':started.isoformat(),'ended_utc':end.isoformat(),'elapsed_seconds':(end-started).total_seconds(),'rc':p.returncode,'timeout':timeout,'recovered':recovered,'model':c['model'],'output':out[-2500:]}
 (r/(target.strftime('%Y%m%dT%H%M%SZ')+'.json')).write_text(json.dumps(row,indent=2)+'\n')
 (r/'LATEST.json').write_text(json.dumps(row,indent=2)+'\n')
 if recovered:
  subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify','[DONE] T088 hourly agy probe recovered after user six-hour luna window; new tasks return flash-medium, preserve already-running luna tasks; inspect AGY_RECOVERY_T088/LATEST.json'],env=e)
  break
else:
 subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify','[BLOCKED] T088 recovery probes stopped after 6 bounded attempts; keep luna pending confirmed recovery; inspect AGY_RECOVERY_T088/LATEST.json'],env=e)
