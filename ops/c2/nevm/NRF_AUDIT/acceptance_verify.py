import json, collections
from pathlib import Path
from datetime import datetime, timezone
root=Path(__file__).resolve().parents[4]
paths=[root/'ops/c2/nevm/NRF/work/rpc_evidence.jsonl',root/'ops/c2/nevm/NRF/luna-high.log']
unique={}; records=[]
for p in paths:
 for i,line in enumerate(p.open(),1):
  if not line.startswith('{"chain_id"'): continue
  try: e=json.loads(line)
  except ValueError: continue
  if 'calls' not in e: continue
  records.append([p.name,i,e['chain_id'],len(e['calls'])])
  for c in e['calls']:
   k=(c.get('timestamp_utc'),c.get('chain_id'),c.get('method'),json.dumps(c.get('params'),sort_keys=True)); unique[k]=c
counts=dict(collections.Counter(str(c['chain_id']) for c in unique.values())); gaps={}
for cid in counts:
 times=sorted(datetime.fromisoformat(c['timestamp_utc']) for c in unique.values() if str(c['chain_id'])==cid)
 gaps[cid]=min((b-a).total_seconds() for a,b in zip(times,times[1:]))
a=json.loads((Path(__file__).parent/'audit.json').read_text())
out={'checked_utc':datetime.now(timezone.utc).isoformat(),'complete_records':records,'distinct_call_lower_bounds':counts,'min_task_gap_seconds':gaps,'429':[{k:c[k] for k in ['timestamp_utc','chain_id','method']} for c in unique.values() if c.get('http_status')==429],'raw_count':sum(c['raw_tx_count'] for c in a['chains'].values()),'eligible_count':sum(c['eligible_count'] for c in a['chains'].values()),'note':'audit.py numeric part rerun; hardcoded RPC/source claims excluded; totals are lower bounds'}
(Path(__file__).parent/'acceptance_check.json').write_text(json.dumps(out,indent=2)+'\n')
print(json.dumps(out))
