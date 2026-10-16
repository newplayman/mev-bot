from pathlib import Path
import json,hashlib,os,time,subprocess,re,datetime
C=Path(__file__).parent;D=json.loads((C/'pending-task.json').read_text());A=Path(D['author_root']);AC=Path(D['author_controller']);notify='/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify'
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def write(name,obj):
 with (C/name).open('x') as f:json.dump(obj,f,ensure_ascii=False,indent=2);f.write('\n')
def report(s):subprocess.run([notify,s],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
start=time.monotonic();last=''
try:
 while not (AC/'execution.json').exists():
  if time.monotonic()-start>3600:raise RuntimeError('AUTHOR_STILL_RUNNING_NO_FROZEN_SOURCE_60MIN_WAIT; no second author or audit model started')
  time.sleep(10)
 ex=json.loads((AC/'execution.json').read_text());assert ex['returncode']==0,('AUTHOR_EXIT_NOT0',ex)
 final=A/'FINAL-T595.json';m=None
 if final.exists():
  obj=json.loads(final.read_text())
  for key in ('source_manifest','source_manifest_path','manifest','source_manifest_absolute_path'):
   v=obj.get(key)
   if isinstance(v,str):
    q=Path(v);q=q if q.is_absolute() else A/q
    if q.is_file() and q.suffix=='.json':m=q;break
   if isinstance(v,dict) and isinstance(v.get('path'),str):m=Path(v['path']);m=m if m.is_absolute() else A/m;break
 if m is None:
  ms=list(A.glob('SOURCE-MANIFEST-T595*final*.json'));assert len(ms)==1,('NO_UNAMBIGUOUS_AUTHOR_FINAL_MANIFEST',list(map(str,ms)));m=ms[0]
 src=json.loads(m.read_text());candidate=Path(src.get('candidate') or src.get('candidate_root') or src.get('authoritative_candidate') or '')
 assert candidate.is_absolute() and candidate.is_dir() and candidate.is_relative_to(A),('BAD_AUTHOR_CANDIDATE',str(candidate))
 fs=src.get('candidate_files') or src.get('files');assert isinstance(fs,list) and fs,('SOURCE_MANIFEST_SCHEMA_NOT_RECOGNIZED',list(src))
 for row in fs:
  assert isinstance(row,dict) and 'path' in row and 'sha256' in row
  p=candidate/row['path'];assert p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(candidate.resolve()) and sha(p)==row['sha256'],('SOURCE_PIN_FAIL',str(p))
 parent=A.parent/'evidence-t579-20261016T190438Z/SOURCE-MANIFEST-T579-final.json';assert sha(parent)=='6764763cd8910aa2c4031533fb026e2562de69438a0701c55c1da074719768f3'
 pd=json.loads(parent.read_text())
 for rel,h in pd['frozen_pins'].items():assert sha(candidate/rel)==h,('FROZEN_PIN_CHANGED',rel)
 freeze={'author_root':str(A),'author_actual_pid':ex['pid'],'author_execution':ex,'author_final_metadata':str(final) if final.exists() else None,'source_manifest':str(m),'source_manifest_sha256':sha(m),'candidate':str(candidate),'source_files_verified':len(fs),'frozen_pin_count':len(pd['frozen_pins']),'frozen_pins':pd['frozen_pins'],'parent_manifest':str(parent),'parent_manifest_sha256':sha(parent),'frozen_at_utc':now(),'selection':'explicit author FINAL metadata or unique author root SOURCE-MANIFEST-T595*final*.json after exit; never choose candidate-v* by newest timestamp','production_actions':0}
 write('AUTHORITATIVE-FREEZE.json',freeze)
 subprocess.run(['git','init','-q',D['worktree']],check=True)
 env=os.environ.copy();env['CODEX_HOME']='/Volumes/My Passport/Local-Migrations/codex-t2/home';env['TMPDIR']=str(C/'tmp');env['PYTHONDONTWRITEBYTECODE']='1'
 spec=Path(D['spec']);assert sha(spec)==D['spec_sha256'];log=C/'audit.log';fh=log.open('x')
 argv=['codex','exec','-c','model=gpt-6-luna','-c','model_reasoning_effort=xhigh','-c','sandbox_mode="danger-full-access"','-c','approval_policy="never"',spec.read_text()]
 p=subprocess.Popen(argv,cwd=D['worktree'],env=env,stdin=subprocess.DEVNULL,stdout=fh,stderr=subprocess.STDOUT,start_new_session=True)
 write('dispatch.json',{**D,'actual_pid':p.pid,'start_utc':now(),'log':str(log),'authoritative_freeze':str(C/'AUTHORITATIVE-FREEZE.json'),'authoritative_freeze_sha256':sha(C/'AUTHORITATIVE-FREEZE.json'),'model':'gpt-6-luna','effort':'xhigh','new_session':True,'not_resume_author':True})
 report(f"[ESCALATE] T598完整非作者全链审已实际起luna xhigh PID{p.pid}，T595作者已退出/冻结{len(fs)}源/六pin等{len(pd['frozen_pins'])}同；spec{D['spec_sha256'][:8]}，ROOT{D['out']}；缺scope或机器匹配REJECT/待修，非资金最终A。")
 t=time.monotonic();sent=False
 while p.poll() is None:
  if time.monotonic()-t>=1200 and not sent:report(f"[DONE] [CHECK] T598完整非作者审20min检查点 actual{p.pid}，核原review/tests/SHA，不凭在跑或exit通过；{C}");sent=True
  time.sleep(10)
 fh.close();write('execution.json',{'pid':p.pid,'returncode':p.returncode,'end_utc':now(),'log_bytes':log.stat().st_size,'production_actions':0})
 report(f"[DONE] T598完整最终sender非作者全链审luna xhigh实际PID{p.pid}退出待验，rc{p.returncode}/log{log.stat().st_size}B；原件{C}；不得当一级最终A或签发许可。")
except Exception as e:
 write('guard-blocked.json',{'error':repr(e),'utc':now(),'model_spawned':(C/'dispatch.json').exists(),'production_actions':0})
 report(f"[ESCALATE] T598冻结后独审守护停在输入检查：{e!r}；不猜移动候选、不重复派作者；原件{C}")
