from pathlib import Path
import subprocess,json,datetime,os
r=Path(__file__).resolve().parent;env=os.environ.copy();env['T2_ART']='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3'
with (r/'agy-flash-medium.log').open('w') as log:
 p=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-medium','--print',(r/'SPEC.md').read_text()],cwd='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n011-volume-cost',stdout=log,stderr=subprocess.STDOUT)
 start=datetime.datetime.now(datetime.timezone.utc)
 (r/'STARTED.json').write_text(json.dumps({'utc':start.isoformat(),'deadline_utc':(start+datetime.timedelta(minutes=30)).isoformat(),'pid':p.pid,'model':'gemini-3.8-flash-medium','worktree':'/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n011-volume-cost'},indent=2))
 try:rc=p.wait(timeout=1800)
 except subprocess.TimeoutExpired:p.terminate();rc=124
 done=(r/'DELIVERY_CN.md').exists() and (r/'RESULT.json').exists()
 subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',('[DONE] ' if done else '[ESCALATE] ')+'N011 six-chain volume/cost finite executor rc='+str(rc)+'; '+str(r/'DELIVERY_CN.md')],env=env)
