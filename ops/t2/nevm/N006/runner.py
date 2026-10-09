import datetime,json,os,subprocess,sys,time,fcntl
from pathlib import Path
ROOT=Path(__file__).resolve().parent
PRIMARY=ROOT.parents[3]
DATA=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm')
C=sys.argv[1].lower();UP=C.upper();WT=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004')/('wt-nevm-n006-'+C)
NOTIFY='/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify'
ENV=os.environ.copy();ENV['T2_ART']=str(PRIMARY)
def stamp():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def emit(message):
 with (ROOT/(UP+'-events.jsonl')).open('a') as f:f.write(json.dumps({'utc':stamp(),'message':message},ensure_ascii=False)+'\n')
 subprocess.run([NOTIFY,message],env=ENV,capture_output=True,timeout=20)
def state(phase,**kw):
 p=ROOT/(UP+'-state.json');temp=p.with_suffix('.tmp');temp.write_text(json.dumps({'chain':UP,'utc':stamp(),'phase':phase,**kw},ensure_ascii=False,indent=2));temp.replace(p)
def pid_matches(pid,needle):
 r=subprocess.run(['ps','-p',str(pid),'-o','command='],capture_output=True,text=True)
 return needle in r.stdout and str(DATA/C) in r.stdout
def ready():
 if C in ['sol','xrpl','sei']:return True,'N006 explicitly completed'
 if C=='xlm':
  p=DATA/'xlm/runs/run_20261009_165345_8871/N002_COMPLETED.json'
  return p.exists(),'corrected XLM 24-PSU completion'
 path=DATA/C/'run_20261009_corrected'/('collection_state.json' if C=='sui' else 'progress.json')
 pid=3695 if C=='sui' else 11769;needle='nevm_sui_collect.py' if C=='sui' else 'nevm_strk_collector.py'
 deadline='2026-10-09T20:33:15+00:00' if C=='sui' else '2026-10-09T20:56:02+00:00'
 if not path.exists():return False,'missing corrected run metadata'
 try:
  d=json.loads(path.read_text());done=d.get('completed_checkpoints',0) if C=='sui' else d.get('blocks_completed',0);target=d.get('target_checkpoints',2500) if C=='sui' else d.get('blocks_total',600)
  if done>=target and target>0:return True,'full planned collection; validate closed raw'
 except (ValueError,OSError):return False,'metadata currently incomplete'
 if not pid_matches(pid,needle):return True,'collector exited; account completed/partial raw honestly'
 if datetime.datetime.now(datetime.timezone.utc)>=datetime.datetime.fromisoformat(deadline):return True,'original collection deadline; closed raw partial only'
 return False,'collector active; script waiting'
def render():
 cols=['window','sampling','strict_success_count','qualified_actor_failed_count','priced_gross_usd','fee_tip_failure_cost_usd','priced_net_usd','net_usd_per_day_ci95','unpriced_count','signers','owned_program_clusters','top1_usd','top1_txshares','clusters_ge10_usd_per_day','median_tx_net_usd','ordering','data_cost','tool_difficulty']
 with (ROOT/'render.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  lines=['# N-003 六链会计汇总（逐链待二级验收稿）','','N-006：各链会计并行接续。下表执行器结果均为待二级抽查；未经三笔原始金额/主体复核不能称最终净利或闸门结论。UNKNOWN 不填0。G1–G4由一级裁决。','','| 链 | 窗口 | 抽样 | 严格成功 | 合格账户失败 | 已价毛利USD | 费/小费/失败成本USD | 已价净利USD | USD/天及95%CI | 未价笔数 | 签名者数 | 自有程序聚类数 | top1USD | top1笔数 | >=10USD/天聚类 | 单笔净利中位USD | 排序 | 数据成本 | 难度 | 验收状态 |','|'+'---|'*20]
  for ch in ['SOL','XRPL','SEI','STRK','SUI','XLM']:
   p=ROOT/(ch+'-row.json');d={}
   if p.exists():
    try:d=json.loads(p.read_text())
    except (ValueError,OSError):pass
   values=[]
   for k in cols:
    v=d.get(k,'UNKNOWN');v=json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else str(v);values.append(v.replace('|','/').replace('\n',' ')[:600])
   st=ROOT/(ch+'-state.json');phase='待脚本接续'
   if st.exists():
    try:phase=json.loads(st.read_text()).get('phase',phase)
    except (ValueError,OSError):pass
   lines.append('| '+ch+' | '+' | '.join(values)+' | '+('待二级三笔抽查' if d else phase)+' |')
  lines+=['','证据和提议行：ops/t2/nevm/N006/<CHAIN>-row.json；逐链交付DELIVERY_<CHAIN>_CN.md。','本表为派工器写入的候选结果；发布最终验收行需二级实际复核，不能用待验收表作P4/经济路线放行。']
  out=PRIMARY/'docs/onchain-research/nevm/N003_CENSUS_CN.md';out.parent.mkdir(parents=True,exist_ok=True);tmp=out.with_suffix('.tmp');tmp.write_text('\n'.join(lines)+'\n');tmp.replace(out)
state('SCRIPT_WAITING',watcher_pid=os.getpid(),model='gemini-3.8-flash-high');render()
hard=datetime.datetime.fromisoformat('2026-10-09T22:00:00+00:00')
while True:
 ok,why=ready()
 if ok:break
 if datetime.datetime.now(datetime.timezone.utc)>=hard:
  state('ESCALATE',reason=why);emit('[ESCALATE] N006 '+UP+' watcher deadline missing completion metadata');sys.exit(2)
 time.sleep(60)
state('ACCOUNTING_RUNNING',readiness=why,watcher_pid=os.getpid(),model='gemini-3.8-flash-high');render()
emit('[STARTED] N006 '+UP+' agy flash-high accounting; '+why)
# Two transient executor attempts maximum. No model supervision / independent review loop.
for attempt in [1,2]:
 log=ROOT/(UP+'-agy-high-'+str(attempt)+'.log')
 with log.open('w') as lf:
  proc=subprocess.Popen(['/Users/bendu/.local/bin/agy-cpa','--dangerously-skip-permissions','--model','gemini-3.8-flash-high','--print',(ROOT/(UP+'-SPEC.md')).read_text()],cwd=WT,stdout=lf,stderr=subprocess.STDOUT)
  state('ACCOUNTING_RUNNING',model_pid=proc.pid,watcher_pid=os.getpid(),attempt=attempt,log=str(log),model='gemini-3.8-flash-high');render()
  try:rc=proc.wait(timeout=2700)
  except subprocess.TimeoutExpired:
   proc.terminate();state('ESCALATE',reason='finite 45min accounting task limit',model_pid=proc.pid);render();emit('[ESCALATE] N006 '+UP+' accounting timeout; no automatic model upgrade');sys.exit(2)
 delivery=ROOT/('DELIVERY_'+UP+'_CN.md');row=ROOT/(UP+'-row.json')
 if delivery.exists() and row.exists():
  state('DELIVERY_READY_PENDING_T2',attempt=attempt,returncode=rc,delivery=str(delivery),row=str(row));render();emit('[DONE] N006 '+UP+' accounting delivery ready: '+str(delivery)+'; N003 row pending T2 three-raw check');sys.exit(0)
 if rc!=0 and attempt==1:
  emit('[ESCALATE] N006 '+UP+' first agy executor exit '+str(rc)+'; one same-tier retry scheduled');time.sleep(60);continue
 state('ESCALATE',attempt=attempt,returncode=rc,reason='missing accounting delivery/row');render();emit('[ESCALATE] N006 '+UP+' accounting lacks delivery; max2 agy attempts, inspect '+str(log));sys.exit(2)
