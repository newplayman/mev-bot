BASE='/home/ubuntu/ohio_research/g2-live-shadow-v3-20261016T035837Z'
LEDGER='/home/ubuntu/ohio_research/g2_live_shadow/host-ledger'
from pathlib import Path
import os,json,stat
b=Path(BASE);b.mkdir(mode=0o700)
for n in ['bin','config','runs','logs','preflight']:(b/n).mkdir(mode=0o700)
l=Path(LEDGER);st=l.lstat()
assert st.st_uid==os.getuid() and not stat.S_ISLNK(st.st_mode) and stat.S_IMODE(st.st_mode)==0o700
print(json.dumps({'base':str(b),'mode':oct(stat.S_IMODE(b.stat().st_mode)),'shared_ledger':str(l),'service_started':False}))
