from pathlib import Path
import subprocess,json,datetime,os,signal
r=Path(__file__).resolve().parent
cfg=json.loads((r/'CONFIG.json').read_text())
with (r/'executor.log').open('w') as log:
 p=subprocess.Popen(['/opt/homebrew/bin/codex','exec','--model','gpt-6-luna','-c','model_reasoning_effort="medium"','--dangerously-bypass-approvals-and-sandbox','--json','-'],cwd=cfg['worktree'],stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,text=True)
 start=datetime.datetime.now(datetime.timezone.utc)
 deadline=datetime.datetime.fromisoformat(cfg['hard_deadline_utc'])
 budget=max(1,(deadline-start).total_seconds())
 (r/'STARTED.json').write_text(json.dumps({'utc':start.isoformat(),'deadline_utc':deadline.isoformat(),'executor_pid':p.pid,'process_group':p.pid,'model':'gpt-6-luna','reasoning_effort':'medium','worktree':cfg['worktree'],'authorization':'INBOX 2026-10-11T09:45Z N-E/N-F luna medium and08:15 temporary luna-only authorization'},indent=2)+'\n')
 p.stdin.write((r/'SPEC.md').read_text());p.stdin.close()
 try:rc=p.wait(timeout=budget)
 except subprocess.TimeoutExpired:
  os.killpg(p.pid,signal.SIGTERM)
  try:p.wait(timeout=10)
  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
  rc=124
 (r/'ENDED.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rc':rc,'result_present':(Path(cfg['worktree'])/cfg['result_path']).exists(),'delivery_present':(Path(cfg['worktree'])/cfg['delivery_path']).exists()},indent=2)+'\n')
