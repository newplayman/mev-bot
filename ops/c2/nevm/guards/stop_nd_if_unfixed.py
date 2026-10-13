#!/usr/bin/env python3
import json,time,datetime,subprocess,sys
from pathlib import Path
state_path=Path(sys.argv[1]); notify='/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify'
while True:
    s=json.loads(state_path.read_text()); cutoff=datetime.datetime.fromisoformat(s['deadline_utc'].replace('Z','+00:00')).timestamp()
    if s.get('fix_verified') is True: break
    if time.time()>=cutoff:
        pid=int(s['target_pid']); frag=s['command_fragment']
        code="import os,signal,pathlib; p="+str(pid)+"; f="+repr(frag)+"; q=pathlib.Path('/proc')/str(p)/'cmdline'; c=q.read_bytes().decode().replace(chr(0),' ') if q.exists() else ''; assert not c or f in c, 'PID command mismatch'; os.kill(p,signal.SIGTERM) if c else None; print('stop requested' if c else 'already exited')"
        result=subprocess.run(['ssh','-o','ConnectTimeout=20','u26d','python3 -'],input=code,text=True,capture_output=True,timeout=30)
        print(result.stdout,result.stderr,flush=True)
        tag='[DONE]' if result.returncode==0 else '[ESCALATE]'
        subprocess.run([notify,tag+' ND-F半天修复未验收截止，研究采集PID'+str(pid)+'已请求停止；rc='+str(result.returncode)],check=False)
        break
    time.sleep(min(30,max(.1,cutoff-time.time())))
