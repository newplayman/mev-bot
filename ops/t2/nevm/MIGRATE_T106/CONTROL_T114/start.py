from pathlib import Path
import subprocess,json,datetime,os,time,sys
ROOT=Path(__file__).resolve().parents[5]
CONTROL=Path(__file__).resolve().parent
NOTIFY='/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify'
started=time.monotonic(); selected=None
while time.monotonic()-started<900:
 r=subprocess.run(['pgrep','-P','97719'],capture_output=True,text=True)
 ids=[int(x) for x in r.stdout.split() if x.isdigit()]
 if len(ids)==1:
  cmd=subprocess.run(['ps','-ww','-p',str(ids[0]),'-o','command='],capture_output=True,text=True).stdout
  if 'evm_arb_census.py' in cmd and 'campaign_20261011T064927Z' in cmd:
   selected=ids[0];break
 if len(ids)>1:break
 time.sleep(5)
rc=21
if selected:
 (CONTROL/'BOUNDARY_SELECTED.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'child':selected,'command':cmd},indent=2)+'\n')
 args=[sys.executable,str(ROOT/'tools/onchain_research/nevm_migrate_t106_controller.py'),'--execute','--reviewed-by-t2','--runner','97716','--launcher','97719','--child',str(selected),'--reviewed-other-nevm-data-bytes','659620']
 with (CONTROL/'controller.log').open('w') as log:
  proc=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,text=True)
  (CONTROL/'CONTROLLER_STARTED.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'pid':proc.pid,'args':args},indent=2)+'\n')
  rc=proc.wait()
ended={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rc':rc,'selected_child':selected,'phase':'controller completed; inspect log for remote PID' if selected else 'no pinned collector child within15min; original campaign untouched'}
(CONTROL/'ENDED.json').write_text(json.dumps(ended,indent=2)+'\n')
subprocess.run([NOTIFY,('[DONE]' if rc==0 else '[BLOCKED]')+' T114 NC migration controller rc='+str(rc)+'; inspect '+str(CONTROL/'ENDED.json')+' and controller.log for actual final snapshot/remote PID evidence'],env={**os.environ,'T2_NAME':'nevm','T2_ART':str(ROOT)},timeout=20,check=False)
