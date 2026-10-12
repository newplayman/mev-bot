#!/bin/bash
# Poll Ohio every 120s (read-only) until C006 watcher process appears; notify c2 then exit. Hard stop 10/12 23:59Z.
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
END=$(date -j -u -f %Y-%m-%dT%H:%M:%S 2026-10-12T23:59:00 +%s)
while [ "$(date -u +%s)" -lt "$END" ]; do
  out=$(ssh -i ~/.ssh/aws-rh.pem -o ConnectTimeout=8 -o BatchMode=yes ubuntu@18.188.1.151 'pgrep -f "c006-timed-autofire/watcher.py|watcher.py --config" | head -3; ls /home/ubuntu/ohio_research/c006-timed-autofire/*.pid /home/ubuntu/ohio_research/c006-timed-autofire/*.lock 2>/dev/null' 2>/dev/null)
  if [ -n "$out" ]; then "$N" "[c2-liq 自检] C006 Ohio watcher 已启动，开始验收
$out"; exit 0; fi
  sleep 120
done
"$N" "[c2-liq 自检] C006 startwatch 到期未见 watcher 启动"
