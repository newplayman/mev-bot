from pathlib import Path
import subprocess,json,datetime,sys,os,time
r=Path(__file__).resolve().parent;c=sys.argv[1].upper();primary=r.parents[3];env=os.environ.copy();env['T2_ART']=str(primary);wt=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004')/('wt-nevm-n008-'+c.lower());notify='/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify'
if c=='STRK':
 while datetime.datetime.now(datetime.timezone.utc)<datetime.datetime.fromisoformat('2026-10-09T20:56:02+00:00'):
  path=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/run_20261009_corrected/progress.json')
  try:d=json.loads(path.read_text());done=d.get('blocks_completed',0)>=d.get('blocks_total',600)
  except (OSError,ValueError):done=False
  ps=subprocess.run(['ps','-p','11769','-o','command='],capture_output=True,text=True)
  if done or 'nevm_strk_collector.py' not in ps.stdout:break
  time.sleep(60)
with (r/(c+'-agy-flash-high.log')).open('w') as log:
 p=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-high','--print',(r/(c+'-SPEC.md')).read_text()],cwd=wt,stdout=log,stderr=subprocess.STDOUT)
 (r/(c+'-STARTED.json')).write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'model':'gemini-3.8-flash-high','pid':p.pid,'scope':'N008 positive-priced upper screen, no independent re-review','worktree':str(wt)},indent=2))
 try:rc=p.wait(timeout=1800)
 except subprocess.TimeoutExpired:p.terminate();rc=124
 done=(r/('DELIVERY_'+c+'_CN.md')).exists() and (r/(c+'-row.json')).exists()
 subprocess.run([notify,('[DONE] ' if done else '[ESCALATE] ')+'N008 '+c+' finite upper executor ended rc='+str(rc)+'; '+str(r/('DELIVERY_'+c+'_CN.md'))],env=env)
