from pathlib import Path
import subprocess,json,datetime,os,signal,sys
p=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow');task=sys.argv[1];meta=json.loads((p/(task+'-1515-deadline.json')).read_text());w=Path(meta['cwd']);deadline=datetime.datetime.fromisoformat(meta['deadline_utc']);spec=w/'ops/t2/liq/T001'/('R044'+task+'-SPEC.md')
assert spec.read_text().splitlines()[0]=='unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.', 'missing mandatory unattended first line'
with (p/(task+'-agy-flash-high-1515.log')).open('w') as log:
 child=subprocess.Popen(['agy-cpa','--mode','accept-edits','--dangerously-skip-permissions','--model',meta['model'],'-p',spec.read_text()],cwd=w,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 proof={**meta,'worker_pid':child.pid,'wrapper_pid':os.getpid()}
 guardlog=(p/(task+'-1515-pid-guard.log')).open('w')
 guard=subprocess.Popen(['sh',str(Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3')/'ops/t2/liq/bin/pid-guard.sh'),str(child.pid),'R044'+task,'DONE'],stdout=guardlog,stderr=subprocess.STDOUT,start_new_session=True)
 proof['independent_guard_pid']=guard.pid;(p/(task+'-1515-dispatch.json')).write_text(json.dumps(proof,indent=2)+'\n');print(json.dumps(proof),flush=True)
 try:rc=child.wait(timeout=max(1,(deadline-datetime.datetime.now(datetime.timezone.utc)).total_seconds()))
 except subprocess.TimeoutExpired:
  os.killpg(child.pid,signal.SIGTERM)
  try:child.wait(timeout=5)
  except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
  rc=124
 (p/(task+'-1515-worker-exit.json')).write_text(json.dumps({'exit_code':rc,'ended_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'worker_pid':child.pid})+'\n')
 if rc!=0:subprocess.run(['/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify','[BLOCKED] R044'+task+' 执行器exit='+str(rc)+'，独立PID守护已挂；待二级验收并按阶梯v2处理。'],timeout=30)
