import subprocess,os,json,datetime
from pathlib import Path
p=Path(__file__).resolve().parent
env=os.environ.copy();env["CODEX_HOME"]="/Volumes/My Passport/Local-Migrations/codex-t2/home"
cmd=["codex","exec","-C","/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-t108-audit-20261013","-c","model=gpt-6-luna","-c","model_reasoning_effort=xhigh","--dangerously-bypass-approvals-and-sandbox","-"]
with (p/"SPEC-LUNA-HEALTH-RESUME.md").open() as src,(p/"luna-health-resume.log").open("ab") as log:
 child=subprocess.Popen(cmd,stdin=src,stdout=log,stderr=log,env=env)
 (p/"luna-health-resume.pid").write_text(str(child.pid)+"\n");print("codex started pid="+str(child.pid),flush=True)
 rc=child.wait();(p/"luna-health-resume-exit.json").write_text(json.dumps({"pid":child.pid,"exit_code":rc,"ended_utc":datetime.datetime.now(datetime.timezone.utc).isoformat()})+"\n")
