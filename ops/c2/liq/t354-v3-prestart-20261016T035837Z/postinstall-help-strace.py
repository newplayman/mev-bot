BASE='/home/ubuntu/ohio_research/g2-live-shadow-v3-20261016T035837Z'
CONF='# G2_SHADOW_BASE defaults to /home/ubuntu/ohio_research/g2_live_shadow (override by exporting it before running the start script)\n# copy to $G2_SHADOW_BASE/config/live-shadow.conf and edit; sourced by start-live-shadow.sh (no secrets belong here; none are read)\nG2_HOST_LEDGER_DIR=/home/ubuntu/ohio_research/g2_live_shadow/host-ledger     # MUST be the dir every relay connector on this host shares (0700)\nG2_MAX_RSS_MB=1200          # 3.8 GB host: in-process watchdog: exits cleanly above this RSS\nG2_NICE=10\nG2_ROLLUP_SECS=3600         # hourly rollup rows in rollup.jsonl\n#G2_L2_BLOCK_OFFSET=        # optional; verified against the node by block hash before use; if empty it is calibrated automatically\n#G2_LEGACY_FEED_LOCK=/home/ubuntu/ohio_research/liq-feed.lock   # optional extra mutual exclusion with the old r040 feed (confirm path read-only first)\n#G2_RELAY_URL=ws://172.31.20.134:9642   # allowlisted default; anything else is refused in code\n#G2_RPC_URL=http://172.31.20.134:8547   # allowlisted default; anything else is refused in code\n#G2_KNOWN_PIDFILES="/path/to/known-feed.pid"   # optional: PID files of other relay connectors; start refuses if such a PID is alive (checked by PID only, no process scanning)\n# ---- v3 nodestate fast path (shadow only): measures feed->own-node newHeads lag and reads pool state by block hash on each node head\n#G2_NODESTATE=1                                  # 1 (default) = enabled; 0 = full-execution path only (no connection to :8548)\n#G2_NODE_WS_URL=ws://172.31.20.134:8548          # allowlisted default; anything else is refused in code. ONE WebSocket; own ledger files host-connect-nodews-8548.jsonl / host-active-nodews-8548.lock inside G2_HOST_LEDGER_DIR\n#G2_NODESTATE_READ_MODE=all                      # all (read every universe pool on every head) | receipts (eth_getBlockReceipts first, read only pools that logged)\n\n# T354 explicit record-only nodestate settings; no production secret.\nG2_NODESTATE=1\nG2_NODESTATE_READ_MODE=all\n'
from pathlib import Path
import subprocess,json,os,stat,hashlib
b=Path(BASE)
conf=b/'config/live-shadow.conf'
with conf.open('x') as f:f.write(CONF)
os.chmod(conf,0o600)
for p in (b/'bin').iterdir():os.chmod(p,0o700)
for p in (b/'config').iterdir():os.chmod(p,0o600)
checks=[]
for l in (b/'SHA256SUMS').read_text().splitlines():
 h,rel=l.split(maxsplit=1);p=b/rel;actual=hashlib.sha256(p.read_bytes()).hexdigest();checks.append({'path':rel,'expected':h,'actual':actual});assert actual==h
cmd=['strace','-f','-o',str(b/'preflight/help.strace'),'-e','trace=network,openat',str(b/'bin/g2-live-shadow'),'--help']
p=subprocess.run(cmd,env={'HOME':'/home/ubuntu','PATH':'/usr/bin:/bin','LANG':'C'},capture_output=True,text=True,timeout=10)
for n,v in [('help.stdout',p.stdout),('help.stderr',p.stderr)]:
 with (b/'preflight'/n).open('x') as f:f.write(v)
t=(b/'preflight/help.strace').read_text();network=[l for l in t.splitlines() if any(x in l for x in ['socket(','connect(','sendto(','bind(','listen('])];key=[l for l in t.splitlines() if any(x in l.lower() for x in ['secrets/','probe_key','private_key','mnemonic'])]
assert p.returncode==0 and not network and not key
print(json.dumps({'utc':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),'base':str(b),'file_checks':checks,'config_sha256':hashlib.sha256(conf.read_bytes()).hexdigest(),'help_returncode':p.returncode,'help_stdout_sha256':hashlib.sha256(p.stdout.encode()).hexdigest(),'network_syscalls':network,'key_open_lines':key,'help_has_nodestate':'nodestate' in p.stdout,'service_started':False,'relay_connection_attempts':0,'nodews_connection_attempts':0}))
