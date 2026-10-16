from pathlib import Path
import os,stat,json
base=Path("/home/ubuntu/ohio_research/g2-live-shadow-20261016T001948Z");base.mkdir(mode=0o700)
for n in ["bin","config","runs","logs","preflight"]:(base/n).mkdir(mode=0o700)
canonical=Path("/home/ubuntu/ohio_research/g2_live_shadow")
if not canonical.exists():canonical.mkdir(mode=0o700)
else:
 s=canonical.lstat()
 if stat.S_ISLNK(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:raise SystemExit("canonical parent metadata not approved")
ledger=canonical/"host-ledger"
if not ledger.exists():ledger.mkdir(mode=0o700)
else:
 s=ledger.lstat()
 if stat.S_ISLNK(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:raise SystemExit("canonical ledger metadata not approved")
print(json.dumps({"base":str(base),"base_mode":oct(stat.S_IMODE(base.stat().st_mode)),"shared_ledger":str(ledger),"uid":os.getuid(),"service_started":False}))
