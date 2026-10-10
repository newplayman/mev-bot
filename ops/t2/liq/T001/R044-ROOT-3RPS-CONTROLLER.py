from pathlib import Path
import subprocess,json,os,datetime
P=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow'); M=json.loads((P/'retry-deployment-active.json').read_text()); REM=M['remote_dir']; RUN=M['run_id']
SSH=['ssh','-i',str(Path.home()/'.ssh/aws-rh.pem'),'-o','BatchMode=yes','-o','ConnectTimeout=15','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','ubuntu@3.18.104.246']
NOTIFY='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify'
def notify(msg): subprocess.run([NOTIFY,msg],timeout=30,check=True)
def remote(cmd,name,budget):
 with (P/(RUN+'-'+name+'.log')).open('w') as log:
  r=subprocess.run(SSH+[cmd],stdout=log,stderr=subprocess.STDOUT,timeout=budget)
 return r.returncode
def state(phase,**kw):
 obj=dict(run_id=RUN,phase=phase,controller_pid=os.getpid(),utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),remote_dir=REM,**kw);(P/'retry-root-run-state.json').write_text(json.dumps(obj,indent=2)+'\n')
PREFIX=f'cd {REM} && export PYTHONPATH={REM}/vendor R044_PACK_DIR={REM}/pack INPUTS_DIR={REM}/pack/inputs ENGINE_BIN={REM}/pack/bin/rh-engine-aarch64-unknown-linux-musl-tri3-9c89292 GATE_PORT=18600 BRIDGE_PORT=18601; '
state('SMOKE_RUNNING')
try:
 rc=remote(PREFIX+f'R044_OUTPUT_DIR={REM}/smoke timeout --signal=TERM --kill-after=10s 1800 bash {REM}/runtime/tools/r044_run_smoke.sh','smoke',1840)
 if rc: raise RuntimeError('SMOKE_EXIT_'+str(rc))
 # Require both delivered PASS and actual engine-applied logs, avoiding header-only false PASS.
 check=f"import json,pathlib; p=pathlib.Path('{REM}/smoke'); rows=[q for q in p.glob('level_*/ACCEPTANCE.json') if json.loads(q.read_text()).get('verdict')=='PASS']; assert len(rows)==1; q=rows[0].parent; met=json.loads((q/'metrics.json').read_text()); assert met.get('total_logs_captured',0)>0,'no actual engine logs'; gate=json.loads((q/'gate.metrics.json').read_text()); assert 0<gate.get('rolling_1s_peak',999)<=3,'global rps exceeds3'; print(q)"
 result=subprocess.run(SSH+['python3 -c '+__import__('shlex').quote(check)],capture_output=True,text=True,timeout=30,check=True);passed=result.stdout.strip();assert passed.startswith(REM+'/smoke/level_') and '\n' not in passed
 state('SMOKE_PASS',pass_smoke_dir=passed)
 notify('[STATUS] R044 3rps单次Ohio冒烟实测PASS（不含hook模型）；actual engine logs>0；run='+RUN+'，PASS目录='+passed+'；现在启动7200s影子（先通知后启动）。本条根自动监督状态。')
 state('FORMAL_RUNNING',pass_smoke_dir=passed)
 rc=remote(PREFIX+f'PASS_SMOKE_DIR={passed} R044_OUTPUT_DIR={REM}/formal timeout --signal=TERM --kill-after=10s 8100 bash {REM}/runtime/tools/r044_run_2h.sh','formal',8140)
 if rc: raise RuntimeError('FORMAL_EXIT_'+str(rc))
 state('FORMAL_FINISHED_NEEDS_RECONCILIATION',pass_smoke_dir=passed)
 notify('[DONE] R044根自动监督：7200s影子已退出0，待根回收原始数据、N..N+3对手采集和B离线分析；run='+RUN+'，不代表研究指标完成。')
except Exception as e:
 state('BLOCKED',reason=str(e))
 notify('[BLOCKED] R044 3rps单次重试停止（不含hook模型）：'+str(e)+'；run='+RUN+'；原始输出保留；不重试额度/UNKNOWN、不起正式运行或新feed。')
 raise
