from pathlib import Path
import subprocess,re,time,datetime
root=Path(__file__).parent
r=subprocess.run(['/Users/bendu/.local/bin/agy-task','/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n001-strk',str(root/'STRK-REVISION-SPEC.md'),str(root/'STRK-agy-revision-1.log'),'gemini-3.8-flash-medium'],capture_output=True,text=True)
print(r.stdout,flush=True)
m=re.search(r'pid=(\d+)',r.stdout)
if m:
 (root/'STRK-revision-pid.txt').write_text(m.group(1)+'\n')
 while True:
  p=subprocess.run(['ps','-p',m.group(1),'-o','stat='],capture_output=True,text=True)
  if not p.stdout.strip() or p.stdout.strip().startswith('Z'): break
  time.sleep(10)
print('worker exited',datetime.datetime.now(datetime.timezone.utc).isoformat(),flush=True)
