from pathlib import Path
import subprocess,json,os,time,datetime,signal
out=Path(__file__).parent;d=json.loads((out/'ROOT_GATE_READY.json').read_text());end=datetime.datetime.fromisoformat(d['deadline_utc']);notify='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify'
ssh=['ssh','-i',str(Path.home()/'.ssh/aws-rh.pem'),'-o','BatchMode=yes','-o','ConnectTimeout=15','ubuntu@3.18.104.246'];remote='/home/ubuntu/ohio_research/r044-shadow/run-20261010T202745Z-alchemy-tenblock'
reason='WORKER_EXIT'
while True:
 try:os.kill(d['worker_pid'],0)
 except ProcessLookupError:break
 if datetime.datetime.now(datetime.timezone.utc)>=end:reason='DEADLINE';break
 time.sleep(10)
stop="kill -TERM -- -"+str(d['remote_wrapper_pid'])+" 2>/dev/null || true"
r=subprocess.run(ssh+[stop],capture_output=True,text=True,timeout=30)
try:os.killpg(d['local_tunnel_pid'],signal.SIGTERM)
except ProcessLookupError:pass
time.sleep(2)
read="python3 - <<'PY'\nimport json,pathlib\np=pathlib.Path('"+remote+"');print(json.dumps({'state':json.loads((p/'formal/gate_state.json').read_text()),'metrics':json.loads((p/'r044c/gate.metrics.json').read_text())}))\nPY"
r=subprocess.run(ssh+[read],capture_output=True,text=True,timeout=30);state={'reason':reason,'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'remote_stop_returncode':r.returncode}
if r.returncode==0:
 evidence=json.loads(r.stdout);state.update(evidence);state['R044C_elements']=evidence['state']['total_elements_emitted']-d['phase_baseline_elements'];assert state['R044C_elements']<=20000
(out/'ROOT_GATE_CLOSED.json').write_text(json.dumps(state,indent=2)+'\n')
subprocess.run([notify,'[STATUS] R044C Ohio同gate已停/隧道已关，reason='+reason+'；账本证据ROOT_GATE_CLOSED.json，请根随C交付验收。本条根脚本状态。'],timeout=30)
