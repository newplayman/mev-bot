from pathlib import Path
import hashlib,json,os,shutil
b=Path('/home/ubuntu/ohio_research/g31d-20261016T095343Z');n=Path('/home/ubuntu/ohio_research/g31e-20261016T200108Z');o={'new_base_absent':not n.exists(),'old_files':{},'permanent_stop':(b/'PERMANENT_STOP.flag').exists(),'host_ledger':{},'disk':dict(zip(('total','used','free'),shutil.disk_usage(b)))}
for rel in ['bin/g2-live-shadow','bin/start-live-shadow.sh','config/live-shadow.conf','config/v2_fee_table.toml','config/universe.json','config/layouts.json','config/evidence.jsonl','config/observation_allowlist.json','run.pid','run.workdir']:
 p=b/rel;o['old_files'][rel]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'mode':oct(p.stat().st_mode&0o777),'nonsymlink':not p.is_symlink()}
 if rel in ('run.pid','run.workdir'):o['old_files'][rel]['text']=p.read_text()
l=Path('/home/ubuntu/ohio_research/g2_live_shadow/host-ledger')
for name in ['host-connect.jsonl','host-connect-nodews-8548.jsonl']:
 p=l/name;rows=[json.loads(s) for s in p.read_text().splitlines()] if p.exists() else [];o['host_ledger'][name]={'exists':p.exists(),'rows':len(rows),'sha256':hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None,'permanent_stop_rows':sum(x.get('event')=='permanent_stop' or x.get('kind')=='permanent_stop' or x.get('permanent_stop') is True for x in rows)}
print(json.dumps(o,indent=2))
