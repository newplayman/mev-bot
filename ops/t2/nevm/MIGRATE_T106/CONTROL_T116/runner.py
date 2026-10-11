from pathlib import Path
import subprocess,json,datetime,os,sys
root=Path(__file__).resolve().parents[5];d=Path(__file__).resolve().parent
args=[sys.executable,'-u',str(root/'tools/onchain_research/nevm_migrate_t106_controller.py'),'--execute','--source-already-stopped','--reviewed-by-t2','--runner','97716','--launcher','97719','--child','58983','--reviewed-other-nevm-data-bytes','659620']
with (d/'controller.log').open('w') as log:
 p=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 (d/'CONTROLLER_STARTED.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'pid':p.pid,'args':args},indent=2)+'\n')
 rc=p.wait()
(d/'ENDED.json').write_text(json.dumps({'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rc':rc},indent=2)+'\n')
subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',('[DONE]' if rc==0 else '[BLOCKED]')+' T116 NC stopped-source migration controller rc='+str(rc)+'; inspect '+str(d/'ENDED.json')+' and controller.log for final verification/remote PID'],env={**os.environ,'T2_NAME':'nevm','T2_ART':str(root)},timeout=20,check=False)
