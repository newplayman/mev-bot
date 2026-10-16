import subprocess,json,sys
from pathlib import Path
from datetime import datetime,timezone
r=Path(__file__).parent;c=json.loads((r/"START.json").read_text())["argv"];f=(r/"timer.stdout").open("x");p=subprocess.Popen(c,stdout=f,stderr=subprocess.STDOUT);(r/"ACTUAL-PID.json").write_text(json.dumps({"pid":p.pid,"utc":datetime.now(timezone.utc).isoformat()})+"\n");rc=p.wait();(r/"EXIT.json").write_text(json.dumps({"returncode":rc,"utc":datetime.now(timezone.utc).isoformat()})+"\n");subprocess.run(["/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify", "[DONE] T517 六小时原UTC截止本地离线汇总退出待验 rc="+str(rc)+" ROOT="+str(r)])
