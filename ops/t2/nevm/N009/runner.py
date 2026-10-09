from pathlib import Path
import subprocess,json,datetime,sys,os
r=Path(__file__).resolve().parent;c=sys.argv[1].upper();primary=r.parents[3];env=os.environ.copy();env['T2_ART']=str(primary);wt=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004')/('wt-nevm-n009-'+c.lower())
with (r/(c+'-agy-flash-high.log')).open('w') as log:
 p=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-high','--print',(r/(c+'-SPEC.md')).read_text()],cwd=wt,stdout=log,stderr=subprocess.STDOUT)
 (r/(c+'-STARTED.json')).write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'model':'gemini-3.8-flash-high','pid':p.pid,'scope':'N009 revised cycle-candidate A-positive upper,30min, no automatic review','worktree':str(wt)},indent=2))
 try:rc=p.wait(timeout=1800)
 except subprocess.TimeoutExpired:p.terminate();rc=124
 done=(r/('DELIVERY_'+c+'_CN.md')).exists() and (r/(c+'-row.json')).exists()
 subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',('[DONE] ' if done else '[ESCALATE] ')+'N009 '+c+' finite cycle-upper executor ended rc='+str(rc)+'; '+str(r/('DELIVERY_'+c+'_CN.md'))],env=env)
