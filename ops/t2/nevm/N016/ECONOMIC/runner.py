from pathlib import Path
import subprocess,json,datetime,os,signal
r=Path(__file__).resolve().parent;c=json.loads((r/'CONFIG.json').read_text());root=Path(c['root']);env=dict(os.environ,T2_ART=c['root'])
def notify(msg):subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',msg],env=env)
def alive(pid):return subprocess.run(['ps','-p',str(pid)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0
limit=datetime.datetime.fromisoformat(c['max_queue_until_utc'])
while True:
 active=0
 for rel in c['blockers']:
  d=root/rel
  if (d/'STARTED.json').exists() and not (d/'ENDED.json').exists():active+=int(alive(json.loads((d/'STARTED.json').read_text())['executor_pid']))
  if (d/'executor.log').exists():
   with (d/'executor.log').open('rb') as f:f.seek(max(0,(d/'executor.log').stat().st_size-20000));tail=f.read().decode(errors='replace').lower()
   if any(x in tail for x in ["you've hit your usage limit",'usage_limit_reached']):
    (r/'BLOCKED.json').write_text(json.dumps({'reason':'codex quota error in blocker; no dispatch'},indent=2)+'\n');notify('[ESCALATE] N016 scheduler stopped: codex quota error, no new executor');raise SystemExit(3)
 if active<2:break
 if datetime.datetime.now(datetime.timezone.utc)>=limit:
  (r/'BLOCKED.json').write_text(json.dumps({'reason':'queue deadline; no executor launched'},indent=2)+'\n');raise SystemExit(3)
 __import__('time').sleep(30)
latest=root/'ops/t2/nevm/N015/AGY_HOURLY_T067/LATEST.json';agy=latest.exists() and json.loads(latest.read_text()).get('recovered',False)
start=datetime.datetime.now(datetime.timezone.utc);deadline=start+datetime.timedelta(seconds=c['budget_seconds']);spec=(r/'SPEC.md').read_text()+'\n实际硬截止UTC '+deadline.isoformat()+'，到时保存部分证据退出。\n'
cmd=['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-medium','--print',spec] if agy else ['/opt/homebrew/bin/codex','exec','--model','gpt-6-luna','-c','model_reasoning_effort="medium"','--dangerously-bypass-approvals-and-sandbox','--json','-']
with (r/'executor.log').open('w') as log:
 p=subprocess.Popen(cmd,cwd=c['worktree'],stdin=None if agy else subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,text=True)
 row={'utc':start.isoformat(),'deadline_utc':deadline.isoformat(),'executor_pid':p.pid,'model':'gemini-3.8-flash-medium' if agy else 'gpt-6-luna','reasoning_effort':None if agy else 'medium','scope':['NEAR','TRON','INJECTIVE'],'active_blockers_before_start':active}
 (r/'STARTED.json').write_text(json.dumps(row,indent=2)+'\n')
 if not agy:p.stdin.write(spec);p.stdin.close()
 notify('[DONE] N016 three-chain offline economic executor actually started; inspect ECONOMIC/STARTED.json; <=2 luna')
 try:rc=p.wait(timeout=c['budget_seconds'])
 except subprocess.TimeoutExpired:
  os.killpg(p.pid,signal.SIGTERM)
  try:p.wait(timeout=10)
  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
  rc=124
 (r/'ENDED.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rc':rc,'result_present':(Path(c['worktree'])/c['result_path']).exists(),'delivery_present':(Path(c['worktree'])/c['delivery_path']).exists()},indent=2)+'\n')
