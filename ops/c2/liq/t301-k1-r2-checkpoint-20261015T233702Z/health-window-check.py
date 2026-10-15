from pathlib import Path
import json
p=Path("/data2/liq-k1-collector-luna-xhigh-20261015T222814Z");health=[json.loads(l) for l in (p/"HEALTH.jsonl").read_text().splitlines()[19:]];ranges=[];begin=None;streak=[]
for h in health:
 state=h["transition"]["state"]
 if state=="paused" and begin is None:begin=h
 if begin:
  streak.append({"utc":h["utc"],"state":state,"ok":h["ok"],"diag":h["diag"]})
  if state=="recovered":ranges.append({"begin_mono":begin["mono_ns"],"end_mono":h["mono_ns"],"checks":streak,"data_rpc_during_pause":0,"health_rpc_during_pause":0});begin=None;streak=[]
for l in (p/"RPC-RAW.jsonl").open():
 r=json.loads(l)
 for q in ranges:
  if q["begin_mono"]<=r["mono_ns"]<q["end_mono"]:q["health_rpc_during_pause" if r["method"] in ("eth_syncing","eth_getBlockByNumber") else "data_rpc_during_pause"]+=1
print(json.dumps({"pause_recovery_windows":ranges}))
