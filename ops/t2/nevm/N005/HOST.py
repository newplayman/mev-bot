from pathlib import Path
import subprocess,re,time,datetime,os
root=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/nevm/N005')
r=subprocess.run(['/Users/bendu/.local/bin/agy-task','/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-cost-watcher',str(root/'SPEC.md'),str(root/'agy-flash-high.log'),'gemini-3.8-flash-high'],capture_output=True,text=True)
(root/'dispatch-output.txt').write_text(r.stdout+r.stderr)
m=re.search(r'pid=(\d+)',r.stdout)
if m:
 (root/'executor.pid').write_text(m.group(1)+'\n')
 while True:
  p=subprocess.run(['ps','-p',m.group(1),'-o','stat='],capture_output=True,text=True)
  if not p.stdout.strip() or p.stdout.strip().startswith('Z'):break
  time.sleep(30)
else:
 env=os.environ.copy();env['T2_ART']='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3'
 subprocess.run(['/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify','[ESCALATE] N005 agy dispatch failed; inspect ops/t2/nevm/N005/dispatch-output.txt'],env=env)
(root/'executor-ended.txt').write_text(datetime.datetime.now(datetime.timezone.utc).isoformat()+'\n')
