from pathlib import Path
import subprocess,json,datetime,os,signal
p=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow');m=json.loads((p/'B-luna-deadline.json').read_text());w=Path(m['cwd']);deadline=datetime.datetime.fromisoformat(m['deadline_utc']);spec=w/'ops/t2/liq/T001/R044B-LUNA-SPEC.md'
with (p/'B-codex-luna-medium.log').open('w') as log:
 child=subprocess.Popen(['/opt/homebrew/bin/codex','exec','--model','gpt-6-luna','-c','model_reasoning_effort="medium"','--dangerously-bypass-approvals-and-sandbox','-C',str(w),'-'],stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 guardlog=(p/'B-luna-pid-guard.log').open('w');guard=subprocess.Popen(['sh','/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/bin/pid-guard.sh',str(child.pid),'R044B-luna-medium','DONE'],stdout=guardlog,stderr=subprocess.STDOUT,start_new_session=True)
 proof={**m,'worker_pid':child.pid,'wrapper_pid':os.getpid(),'independent_guard_pid':guard.pid};(p/'B-luna-dispatch.json').write_text(json.dumps(proof,indent=2)+'\n');(p/'B-active-dispatch.json').write_text(json.dumps(proof,indent=2)+'\n');print(json.dumps(proof),flush=True)
 child.stdin.write(spec.read_bytes());child.stdin.close()
 try:rc=child.wait(timeout=max(1,(deadline-datetime.datetime.now(datetime.timezone.utc)).total_seconds()))
 except subprocess.TimeoutExpired:
  os.killpg(child.pid,signal.SIGTERM)
  try:child.wait(timeout=5)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
  rc=124
 (p/'B-luna-worker-exit.json').write_text(json.dumps({'exit_code':rc,'ended_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'worker_pid':child.pid})+'\n')
 if rc!=0:subprocess.run(['/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify','[BLOCKED] R044B luna medium PID'+str(child.pid)+' exit='+str(rc)+'，独立守护已挂；根验收。'],timeout=30)
