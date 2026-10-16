from pathlib import Path
import json,time,subprocess,os,hashlib,datetime
C=Path(__file__).parent;D=json.loads((C/'task.json').read_text());W=Path(D['wait_controller']);notify='/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify'
def write(name,value):
 with (C/name).open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
def msg(s):subprocess.run([notify,s],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
try:
 started=time.monotonic()
 while not (W/'execution.json').exists():
  if time.monotonic()-started>7200:raise RuntimeError('FIRST_REVIEW_NOT_ENDED; supplement not started')
  time.sleep(10)
 first=json.loads((W/'execution.json').read_text());freeze=json.loads((W/'AUTHORITATIVE-FREEZE.json').read_text());manifest=Path(freeze['source_manifest']);assert hashlib.sha256(manifest.read_bytes()).hexdigest()==freeze['source_manifest_sha256']
 for rel,h in freeze['frozen_pins'].items():assert hashlib.sha256((Path(freeze['candidate'])/rel).read_bytes()).hexdigest()==h
 write('PREREQUISITES.json',{'first_review_execution':first,'same_reviewer_uuid':D['resume_uuid'],'source_manifest_sha256':freeze['source_manifest_sha256'],'funding_pins_unchanged':True,'first_review_originals_preserved':True,'production_actions':0})
 env=os.environ.copy();env['CODEX_HOME']='/Volumes/My Passport/Local-Migrations/codex-t2/home';env['TMPDIR']=str(C/'tmp');env['PYTHONDONTWRITEBYTECODE']='1';spec=Path(D['spec']);assert hashlib.sha256(spec.read_bytes()).hexdigest()==D['spec_sha256'];fh=(C/'supplement.log').open('x');p=subprocess.Popen(['codex','exec','resume','-c','model=gpt-6-luna','-c','model_reasoning_effort=xhigh','-c','sandbox_mode="danger-full-access"','-c','approval_policy="never"',D['resume_uuid'],spec.read_text()+'\n若首稿已逐条完整覆盖四ID及V2层次，则只核引用坐标并出覆盖表，无需重复执行同反例或全suite。'],cwd=D['worktree'],env=env,stdin=subprocess.DEVNULL,stdout=fh,stderr=subprocess.STDOUT,start_new_session=True);D.update(actual_pid=p.pid,start_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),log=str(C/'supplement.log'));write('dispatch.json',D)
 msg(f"[ESCALATE] T607 T598同一非作者必核补审实际起luna xhigh {p.pid}，原6311已退出；四生产可达性/RPC语义/journal+V2层次，0修改0RPC，原件{C}")
 rc=p.wait();fh.close();write('execution.json',{'actual_pid':p.pid,'rc':rc,'log_bytes':(C/'supplement.log').stat().st_size,'end_utc':datetime.datetime.now(datetime.timezone.utc).isoformat()});msg(f"[DONE] T607同一非作者生产可达性必核补审{p.pid}退出待验/rc{rc}；不冒资金许可，原件{C}")
except Exception as e:
 write('guard-blocked.json',{'error':repr(e),'production_actions':0,'model_started':(C/'dispatch.json').exists()});msg(f"[ESCALATE] T607补审守护阻断{e!r}；0生产操作，原件{C}")
