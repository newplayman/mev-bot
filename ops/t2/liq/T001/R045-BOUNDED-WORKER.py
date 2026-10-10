from pathlib import Path
import subprocess,json,datetime,os,signal,sys
out=Path(sys.argv[1]);meta=json.loads((out/'deadline.json').read_text());deadline=datetime.datetime.fromisoformat(meta['deadline_utc']); env=os.environ.copy();env['TMPDIR']=str(out/'tmp');env['PYTHONDONTWRITEBYTECODE']='1'
with (out/'executor.log').open('w') as log:
 child=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model',meta['model'],'-p',Path(meta['spec']).read_text()],cwd=meta['cwd'],env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 with (out/'guardian.log').open('w') as gl:
  guard=subprocess.Popen(['sh',sys.argv[2],str(child.pid),meta['task'],'DONE'],stdout=gl,stderr=subprocess.STDOUT,start_new_session=True)
 proof={**meta,'worker_pid':child.pid,'wrapper_pid':os.getpid(),'independent_guard_pid':guard.pid};(out/'dispatch.json').write_text(json.dumps(proof,indent=2)+'\n')
 try:rc=child.wait(timeout=max(1,(deadline-datetime.datetime.now(datetime.timezone.utc)).total_seconds()))
 except subprocess.TimeoutExpired:
  os.killpg(child.pid,signal.SIGTERM)
  try:child.wait(timeout=5)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
  rc=124
 (out/'exit.json').write_text(json.dumps({'exit_code':rc,'ended_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'worker_pid':child.pid})+'\n')
 if rc!=0:subprocess.run([sys.argv[3],'[BLOCKED] '+meta['task']+' executor exit='+str(rc)+'，请二级验收并按v2处理。'],timeout=30)
