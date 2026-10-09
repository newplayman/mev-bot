from pathlib import Path
import subprocess,json,datetime,os,signal
r=Path(__file__).resolve().parent;env=os.environ.copy();env['T2_ART']='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3'
with (r/'agy-flash-high.log').open('w') as log:
 p=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-high','--print',(r/'SPEC.md').read_text()],cwd='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n014-sol-profiles',stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 start=datetime.datetime.now(datetime.timezone.utc)
 (r/'STARTED.json').write_text(json.dumps({'utc':start.isoformat(),'deadline_utc':(start+datetime.timedelta(minutes=30)).isoformat(),'pid':p.pid,'process_group':p.pid,'model':'gemini-3.8-flash-high','worktree':'/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n014-sol-profiles'},indent=2))
 try:rc=p.wait(timeout=1800)
 except subprocess.TimeoutExpired:
  os.killpg(p.pid,signal.SIGTERM)
  try:p.wait(timeout=10)
  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
  rc=124
 done=(r/'DELIVERY_CN.md').exists() and (r/'RESULT.json').exists()
 (r/'ENDED.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rc':rc,'artifacts_present':done},indent=2))
 subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',('[DONE] ' if rc==0 and done else '[ESCALATE] ')+'N014 SOL14 profiles finite executor rc='+str(rc)+'; '+str(r/'DELIVERY_CN.md')],env=env)
