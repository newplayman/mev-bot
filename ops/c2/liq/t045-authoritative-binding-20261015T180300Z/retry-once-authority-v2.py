from pathlib import Path
import subprocess,datetime,time,os,re,json,hashlib
base=Path(__file__).resolve().parent;root=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3');cfg=json.loads((base/'retry-schedule.json').read_text())
while time.time()<cfg['not_before_epoch']:time.sleep(min(30,max(.01,cfg['not_before_epoch']-time.time())))
for num in ['T231','T232','T233']:
 old=json.loads((base/num/'dispatch.json').read_text());old['spec']=json.loads((base/'retry-binding-overrides.json').read_text()).get(num,old['spec']);now=datetime.datetime.now(datetime.timezone.utc);tag=now.strftime('%Y%m%dT%H%M%SZ');job=base/(num+'-retry');job.mkdir();(job/'tmp').mkdir();label=old['label']+'-EMPTY-RETRY';wt=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004')/('wt-liq-'+label.lower()+'-'+tag)
 q=subprocess.run(['git','worktree','add','--detach',str(wt),'HEAD'],cwd=root,capture_output=True,text=True);assert q.returncode==0,q.stderr;out=wt/('evidence-'+tag);out.mkdir();spec=root/'ops/c2/liq/specs'/f'{label}-{tag}.md';spec.write_text(Path(old['spec']).read_text().replace(old['worktree'],str(wt)).replace(old['out'],str(out))+'\n首轮空退出0B/0产物，原因UNKNOWN；同账号同high唯一延迟重试，不算质量第二轮。再空退出不自动第三次、不切账号。\n')
 env=os.environ.copy();env.pop('PYTHONPATH',None);env.pop('AGY_CPA_TARGET_MODEL',None);env['TMPDIR']=str(job/'tmp');env['AGY_CPA_TRACE_FILE']=str(job/'model-trace.log');p=subprocess.run([str(Path.home()/'.local/bin/agy-task'),str(wt),str(spec),str(job/'worker.log'),'gemini-3.8-flash-high'],capture_output=True,text=True,env=env,start_new_session=True);(job/'launch.stdout').write_text(p.stdout);(job/'launch.stderr').write_text(p.stderr);assert p.returncode==0,p.stderr;w=int(re.search(r'pid=(\d+)',p.stdout).group(1));actual=None
 for _ in range(50):
  for ch in subprocess.run(['pgrep','-P',str(w)],capture_output=True,text=True).stdout.split():
   z=subprocess.run(['ps','-p',ch,'-o','pid=,ppid=,comm='],capture_output=True,text=True).stdout.strip()
   if z.endswith('/Users/bendu/.local/bin/agy'):actual=int(ch)
  if actual:break
  time.sleep(.2)
 assert actual;end=datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(minutes=18);guards=[]
 for mode in ['exit','deadline']:
  g=subprocess.Popen(['python3','/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-p0-relay-semantics-20261014T182750Z/guard.py',mode,label,str(actual),end.isoformat()],stdin=subprocess.DEVNULL,stdout=(job/(mode+'-guard.log')).open('x'),stderr=subprocess.STDOUT,start_new_session=True);guards.append(g.pid)
 h=subprocess.Popen(['python3','/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-create-native-final-independent-20261014T210841Z/hard-window.py',str(actual),str(w),str(end.timestamp()+120),str(job/'hard-stop.json')],stdin=subprocess.DEVNULL,stdout=(job/'hard-guard.log').open('x'),stderr=subprocess.STDOUT,start_new_session=True)
 rec={'task':num,'label':label,'model':'gemini-3.8-flash-high','reason':'首轮空退出；同账号唯一延迟重试','actual_pid':actual,'wrapper_pid':w,'guard_pids':guards,'hard_guard_pid':h.pid,'deadline':end.isoformat(),'spec':str(spec),'spec_sha256':hashlib.sha256(spec.read_bytes()).hexdigest(),'worktree':str(wt),'out':str(out),'job':str(job)};(job/'dispatch.json').write_text(json.dumps(rec,ensure_ascii=False,indent=2));(root/'ops/c2/liq'/f'DISPATCH-{num}-RETRY-{tag}.json').write_text(json.dumps(rec,ensure_ascii=False,indent=2))
 with (root/'ops/c2/liq/TASKS.md').open('a') as f:f.write(f'\n- {now.isoformat()} {num}唯一延迟同high重试 actual{actual}/w{w}/guards{guards}/hard{h.pid}至{end.isoformat()}，首轮0B未验收；0RPC/SSH/签发；OUT{out}。\n')
 subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify',f'[DONE] {num}首轮0B唯一延迟重试已实际起flash-high {actual}/w{w}至{end.isoformat()}，未验收；证{job}/dispatch.json']);print(json.dumps(rec),flush=True)
