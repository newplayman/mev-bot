from pathlib import Path
import subprocess,json,datetime,os
OUT=Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow'); RUN='20261010T202745Z-alchemy-tenblock'; REMOTE='/home/ubuntu/ohio_research/r044-shadow/run-20261010T202745Z-alchemy-tenblock'; PASS='/home/ubuntu/ohio_research/r044-shadow/run-20261010T202745Z-alchemy-tenblock/smoke/tier1-pass-2058Z'; NOTIFY='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify'
statepath=OUT/'R044-NIGHT-AUTH-STATE.json'
def state(phase,**extra):
 s=json.loads(statepath.read_text());s.update(phase=phase,formal_controller_pid=os.getpid(),last_runtime_state=extra);statepath.write_text(json.dumps(s,indent=2)+'\n');(OUT/(RUN+'-formal-run-state.json')).write_text(json.dumps({'phase':phase,'controller_pid':os.getpid(),'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),**extra},indent=2)+'\n')
ssh=['ssh','-i',str(Path.home()/'.ssh/aws-rh.pem'),'-o','BatchMode=yes','-o','ConnectTimeout=15','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','ubuntu@3.18.104.246']
cmd=f'set -a; . /home/ubuntu/ohio_research/r044-shadow/secrets/alchemy_rh.env; set +a; cd {REMOTE} && export PYTHONPATH={REMOTE}/vendor R044_PACK_DIR={REMOTE}/pack INPUTS_DIR={REMOTE}/pack/inputs ENGINE_BIN={REMOTE}/pack/bin/rh-engine-aarch64-unknown-linux-musl-tri3-9c89292 GATE_PORT=18600 BRIDGE_PORT=18601; PASS_SMOKE_DIR={PASS} R044_OUTPUT_DIR={REMOTE}/formal timeout --signal=TERM --kill-after=10s 8100 bash {REMOTE}/runtime/tools/r044_run_2h.sh'
state('FORMAL_RUNNING',remote_dir=REMOTE+'/formal',smoke_adjudication='tier1 20:58Z PASS')
try:
 with (OUT/(RUN+'-formal.log')).open('w') as log:r=subprocess.run(ssh+[cmd],stdout=log,stderr=subprocess.STDOUT,timeout=8140)
 state('FORMAL_FINISHED_NEEDS_RECONCILIATION',exit_code=r.returncode,remote_dir=REMOTE+'/formal')
 subprocess.run([NOTIFY,'[DONE] R044 2h影子已退出'+str(r.returncode)+'；run='+RUN+'；按一级20:58Z收尾口径复核、对账+B分析，退出码不代表最终验收。本条根自动监督状态。'],timeout=30,check=True)
except Exception as e:
 state('BLOCKED',reason=str(e));subprocess.run([NOTIFY,'[BLOCKED] R044 formal controller '+str(e)+'；原始输出保留，根核实Ohio存活状态。'],timeout=30);raise
