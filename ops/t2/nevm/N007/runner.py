from pathlib import Path
import subprocess,sys,os,datetime,json
root=Path(__file__).resolve().parent;c=sys.argv[1].upper();primary=root.parents[3];env=os.environ.copy();env['T2_ART']=str(primary)
wt=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004')/('wt-nevm-n006-'+c.lower())
with (root/(c+'-agy-flash-high.log')).open('w') as log:
 p=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-high','--print',(root/(c+'-SPEC.md')).read_text()],cwd=wt,stdout=log,stderr=subprocess.STDOUT)
 (root/(c+'-STARTED.json')).write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'model':'gemini-3.8-flash-high','pid':p.pid,'scope':'N007 first T2 review correction; next review maximum2'},indent=2))
 try:rc=p.wait(timeout=2400)
 except subprocess.TimeoutExpired:p.terminate();rc=124
 done=(root/('DELIVERY_'+c+'_CN.md')).exists() and (root/(c+'-row.json')).exists()
 message=('[DONE] ' if done else '[ESCALATE] ')+'N007 '+c+' finite revision executor ended rc='+str(rc)+'; '+str(root/('DELIVERY_'+c+'_CN.md'))
 subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',message],env=env)
