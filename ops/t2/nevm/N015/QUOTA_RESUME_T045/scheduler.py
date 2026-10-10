from pathlib import Path
import datetime,time,json,subprocess,os
q=Path(__file__).resolve().parent
c=json.loads((q/'CONFIG.json').read_text())
t=datetime.datetime.fromisoformat(c['not_before_utc'])
while datetime.datetime.now(datetime.timezone.utc)<t:
 time.sleep(min(30,max(0.01,(t-datetime.datetime.now(datetime.timezone.utc)).total_seconds())))
rows=[]
for x in c['tasks']:
 h=Path(x['controller'])
 if (h/'STARTED.json').exists():
  rows.append({'task':x['task'],'status':'SKIPPED_ALREADY_STARTED'});continue
 with (h/'runner.log').open('w') as f:r=subprocess.Popen(['python3',str(h/'runner.py')],stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
 with (h/'watcher.log').open('w') as f:w=subprocess.Popen(['/bin/sh',str(h/'watcher.sh'),str(r.pid),c['root'],x['task'],str(h)],stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
 data={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'runner_pid':r.pid,'watcher_pid':w.pid}
 (h/'DISPATCH.json').write_text(json.dumps(data,indent=2)+'\n');rows.append({'task':x['task'],**data})
(q/'LAUNCHED.json').write_text(json.dumps(rows,indent=2)+'\n')
e=dict(os.environ,T2_ART=c['root'])
subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify','[DONE]/[BLOCKED] N015 T045 quota reset scheduler launched finite agy medium task; inspect STARTED/ENDED; no model bypass'],env=e)
