from pathlib import Path
import subprocess,re,time,datetime
root=Path(__file__).parent
r=subprocess.run(['/Users/bendu/.local/bin/agy-task','/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n001-sol',str(root/'SOL-N004-CORRECTION-SPEC.md'),str(root/'SOL-agy-n004-correction.log'),'gemini-3.8-flash-medium'],capture_output=True,text=True)
print(r.stdout,flush=True)
m=re.search(r'pid=(\d+)',r.stdout)
if m:
 (root/'SOL-n004-correction-pid.txt').write_text(m.group(1)+'\n')
 while True:
  p=subprocess.run(['ps','-p',m.group(1),'-o','stat='],capture_output=True,text=True)
  if not p.stdout.strip() or p.stdout.strip().startswith('Z'): break
  time.sleep(10)
print('worker exited',datetime.datetime.now(datetime.timezone.utc).isoformat(),flush=True)
