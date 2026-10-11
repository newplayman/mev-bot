from pathlib import Path
import subprocess,os,signal,json,datetime,hashlib
r=Path(__file__).resolve().parent
cfg=json.loads((r/'PASSIVE_CONFIG_T085.json').read_text());data=Path(cfg['data_dir']);root=r.parents[3]
start=datetime.datetime.now(datetime.timezone.utc);deadline=start+datetime.timedelta(days=7)
with (data/'collector.log').open('w') as log:
 p=subprocess.Popen(['python3','-u',str(root/'tools/onchain_research/nd_hl_passive.py'),'--config',str(r/'PASSIVE_CONFIG_T085.json'),'--data-dir',str(data),'--hours','168','--interval','5','--max-errors','5'],cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 with (data/'watcher.log').open('w') as wl:
  w=subprocess.Popen(['/bin/sh',str(r/'PASSIVE_WATCH_T085.sh'),str(p.pid),str(int(deadline.timestamp())),str(data)],cwd=root,stdout=wl,stderr=subprocess.STDOUT,start_new_session=True)
 (r/'PASSIVE_STARTED_T085.json').write_text(json.dumps({'utc':start.isoformat(),'deadline_utc':deadline.isoformat(),'collector_pid':p.pid,'collector_pgid':p.pid,'watcher_pid':w.pid,'runner_pid':os.getpid(),'data_dir':str(data),'collector_sha256':hashlib.sha256((root/'tools/onchain_research/nd_hl_passive.py').read_bytes()).hexdigest(),'mode':'7day partial read-only sampler; UNKNOWN economics retained'},indent=2)+'\n')
 try:rc=p.wait(timeout=604800)
 except subprocess.TimeoutExpired:
  try:os.killpg(p.pid,signal.SIGTERM)
  except ProcessLookupError:pass
  try:p.wait(timeout=10)
  except subprocess.TimeoutExpired:
   try:os.killpg(p.pid,signal.SIGKILL)
   except ProcessLookupError:pass
   p.wait()
  rc=124
 (r/'PASSIVE_ENDED_T085.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rc':rc,'data_dir':str(data),'result_present':(data/'RESULT.json').exists()},indent=2)+'\n')
