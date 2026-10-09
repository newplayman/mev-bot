from pathlib import Path
import subprocess,json,datetime,os
r=Path(__file__).resolve().parent;primary=r.parents[3];env=os.environ.copy();env['T2_ART']=str(primary)
with (r/'agy-flash-medium.log').open('w') as log:
 p=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-medium','--print',(r/'SPEC.md').read_text()],cwd='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n010-access-cost',stdout=log,stderr=subprocess.STDOUT)
 (r/'STARTED.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'pid':p.pid,'model':'gemini-3.8-flash-medium','scope':'N010 sixchain desktopresearch cost-access-FOMO30min'},indent=2))
 try:rc=p.wait(timeout=1800)
 except subprocess.TimeoutExpired:p.terminate();rc=124
 done=(r/'DELIVERY_CN.md').exists() and (r/'RESULT.json').exists()
 subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',('[DONE] ' if done else '[ESCALATE] ')+'N010 finite cost-access-FOMO executor ended rc='+str(rc)+'; '+str(r/'DELIVERY_CN.md')],env=env)
