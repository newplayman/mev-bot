import json,subprocess,sys,os,time,signal,fcntl,socket,re,hashlib
from pathlib import Path
from datetime import datetime,timezone
p=Path.cwd();proof=json.loads((p/'preflight-proof.json').read_text());cfg=json.loads((p/'r028-live-config.json').read_text());m=json.loads((p/'deployment-manifest.json').read_text());sha=m['files']['scripts/liq_wsnet/r028_trigger_runner.py']
assert proof['status']=='PREFLIGHT_PASS' and proof['key_opened'] is False and proof['runner_sha256']==sha and proof['config_sha256']==hashlib.sha256((p/'r028-live-config.json').read_bytes()).hexdigest()
assert cfg['max_triggers']==20 and cfg['run_timeout_seconds']==1800
assert cfg['feed_provider']=='rust_sidecar' and cfg['rust_sidecar_lock_path']=='/home/ubuntu/ohio_research/liq-feed.lock' and cfg['rust_sidecar_offline_mock'] is False
assert m['files']['bin/r040-rust-feed']=='a0b2bd47c34542ece326b7d6fbe21a406c51135c88b2ffe1b22f6a987326a33a'
from scripts.liq_wsnet.r028_trigger_runner import validate_budget_ledger
validate_budget_ledger(p/'budget-ledger.json',p/'journal-r041-live.jsonl')
for rel,h in m['files'].items():assert hashlib.sha256((p/rel).read_bytes()).hexdigest()==h
# Fail closed if another feed recorder/runner process or an established connection to any currently resolved feed IP is present.
ips={v[4][0] for v in socket.getaddrinfo('feed.mainnet.chain.robinhood.com',443,type=socket.SOCK_STREAM)}
connections=subprocess.run(['ss','-tnp'],text=True,capture_output=True,check=True).stdout
active=[line for line in connections.splitlines() if 'ESTAB' in line and any(ip+':443' in line for ip in ips)]
ps=subprocess.run(['ps','-eo','pid=,comm=,args='],text=True,capture_output=True,check=True).stdout
procs=[]
for line in ps.splitlines():
 parts=line.strip().split(None,2)
 if len(parts)==3 and parts[1].startswith('python') and any(term in parts[2] for term in ['feed_recorder.py','-m scripts.liq_wsnet.r028_trigger_runner','r029_capture_phase2.py']):procs.append(int(parts[0]))
lock=Path('/home/ubuntu/ohio_research/liq-feed.lock').open('a+')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);fcntl.flock(lock,fcntl.LOCK_UN);lock.close()
evidence={'utc':datetime.now(timezone.utc).isoformat(),'resolved_feed_ips':sorted(ips),'existing_feed_connections':active,'existing_feed_process_pids':procs,'flock_available':True,'runner_sha256':sha,'config_sha256':proof['config_sha256']}
(p/'feed-before.json').write_text(json.dumps(evidence,indent=2)+'\n');assert not active and not procs,'another feed exists'
journal=p/'journal-r041-live.jsonl';assert not journal.exists(),'must not retry or reuse run journal'
run_id='r041-'+p.name.removeprefix('run-')
args=['timeout','1860','/home/ubuntu/ohio_research/r033-smoke/run-20261010T032717Z/venv/bin/python','-m','scripts.liq_wsnet.r028_trigger_runner','--live','--ack-live-risk','--accepted-runner-sha256',sha,'--config',str(p/'r028-live-config.json'),'--preflight-proof',str(p/'preflight-proof.json'),'--journal',str(journal),'--task-run-id',run_id,'--target-pool-evidence',str(p/'target-pool-evidence.json'),'--budget-ledger',str(p/'budget-ledger.json'),'--max-triggers','20','--results-output',str(p/'results-r041.json')]
started=datetime.now(timezone.utc).isoformat();reason='EXIT';t=time.monotonic()
with (p/'live.stdout').open('w') as out,(p/'live.stderr').open('w') as err:
 child=subprocess.Popen(args,stdout=out,stderr=err,start_new_session=True,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','RUST_FEED_URL':'wss://feed.mainnet.chain.robinhood.com'})
 (p/'live-start.json').write_text(json.dumps({'pid':child.pid,'started_utc':started,'command':args,'outer_timeout_seconds':1860,'run_timeout_seconds':1800,'max_triggers':20},indent=2)+'\n')
 print(json.dumps({'status':'LIVE_STARTED','pid':child.pid,'run_id':run_id,'utc':started}),flush=True)
 while child.poll() is None:
  rows=[]
  if journal.exists():
   for line in journal.read_text().splitlines():
    try:rows.append(json.loads(line))
    except json.JSONDecodeError:pass
  if any(row.get('status')=='UNKNOWN' for row in rows):
   reason='UNKNOWN_IMMEDIATE_STOP';os.killpg(child.pid,signal.SIGTERM);break
  if time.monotonic()-t>1870:
   reason='SUPERVISOR_BOUND_STOP';os.killpg(child.pid,signal.SIGTERM);break
  time.sleep(0.05)
 try:code=child.wait(timeout=5)
 except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);code=child.wait()
status={'started_utc':started,'ended_utc':datetime.now(timezone.utc).isoformat(),'exit_code':code,'stop_reason':reason,'wall_seconds':round(time.monotonic()-t,3),'runner_sha256':sha,'config_sha256':proof['config_sha256']}
(p/'live-exit.json').write_text(json.dumps(status,indent=2)+'\n');print(json.dumps(status),flush=True)
