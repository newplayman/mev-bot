from pathlib import Path
import subprocess,datetime,sys,json,os
r=Path(__file__).resolve().parent;c=sys.argv[1];wt=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004')/('wt-nevm-n009-'+c.lower())
cut=datetime.datetime(2026,10,9,20,35,44,tzinfo=datetime.timezone.utc)
remaining=(cut-datetime.datetime.now(datetime.timezone.utc)).total_seconds()
if remaining<=0: sys.exit(124)
env=os.environ.copy();env['T2_ART']=str(r.parents[3])
with (r/(c+'-correction-agy-high.log')).open('w') as log:
 p=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-high','--print',(r/(c+'-CORRECTION-SPEC.md')).read_text()],cwd=wt,stdout=log,stderr=subprocess.STDOUT)
 (r/(c+'-CORRECTION-STARTED.json')).write_text(json.dumps({'pid':p.pid,'deadline_utc':cut.isoformat(),'model':'gemini-3.8-flash-high','worktree':str(wt)},indent=2))
 try: rc=p.wait(timeout=remaining)
 except subprocess.TimeoutExpired: p.terminate();rc=124
 subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify','[DONE] N009 '+c+' correction finite executor rc='+str(rc)+'; '+str(r/('REVISION_'+c+'_CN.md'))],env=env)
