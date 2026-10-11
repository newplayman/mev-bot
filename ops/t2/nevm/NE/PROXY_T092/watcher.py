from pathlib import Path
import subprocess,time,json,os
from datetime import datetime,timezone
from decimal import Decimal
root=Path(__file__).resolve().parent
cfg=json.loads((root/"CONFIG.json").read_text());data=Path(cfg["data_dir"])
results=[]
for stamp in cfg["scheduled_utc"]:
 target=datetime.fromisoformat(stamp).timestamp()
 while time.time()<target:time.sleep(min(30,target-time.time()))
 out=data/stamp[:10]
 if time.time()-target>300:
  out.mkdir(parents=True,exist_ok=True);(out/"RESULT.json").write_text(json.dumps({"status":"MISSED_WINDOW","weekly_proxy_usd":None}))
 else:
  try:subprocess.run(["python3",str(root/"read_once.py"),str(out)],timeout=120,check=True)
  except Exception as e:
   out.mkdir(parents=True,exist_ok=True);(out/"RESULT.json").write_text(json.dumps({"status":"DATA_BLOCKED","error":str(e),"weekly_proxy_usd":None}))
 results.append(json.loads((out/"RESULT.json").read_text()))
 env=dict(os.environ,T2_ART=cfg["primary"])
 subprocess.run([cfg["notify"],"[DONE]/[BLOCKED] NE daily proxy observation saved: "+str(out/"RESULT.json")],env=env)
valid=[Decimal(r["weekly_proxy_usd"]) for r in results if r.get("weekly_proxy_usd") is not None]
mean=sum(valid)/3 if len(valid)==3 else None
final={"samples":results,"mean_weekly_proxy_usd":str(mean) if mean is not None else None,"status":"DATA_BLOCKED" if mean is None else ("ABANDON_PROXY" if mean<3000000 else "CANDIDATE_PROXY"),"basis":"three daily reads, mean24h approximate USD notional *7; proxy only"}
(data/"FINAL.json").write_text(json.dumps(final,indent=2)+"\n")
subprocess.run([cfg["notify"],"[DONE]/[BLOCKED] NE three-day proxy complete; accept "+str(data/"FINAL.json")],env=env)
