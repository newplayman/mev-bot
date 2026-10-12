#!/bin/bash
# From 06:10Z poll every 120s: Ohio watcher PID != 108099 and Mac mirror/bridge PIDs != 5093/5094 -> renewal evidence. Stop 07:30Z.
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
START=$(date -j -u -f %Y-%m-%dT%H:%M:%S 2026-10-12T06:10:00 +%s); END=$(date -j -u -f %Y-%m-%dT%H:%M:%S 2026-10-12T07:30:00 +%s)
while [ "$(date -u +%s)" -lt "$START" ]; do sleep 30; done
while [ "$(date -u +%s)" -lt "$END" ]; do
  o=$(ssh -i ~/.ssh/aws-rh.pem -o ConnectTimeout=8 -o BatchMode=yes ubuntu@18.188.1.151 'pgrep -f "c006-timed-autofire/watcher.py" | tr "\n" " "; pgrep -f supervisor_min.py | tr "\n" " "' 2>/dev/null)
  m=$(pgrep -f "mirror_daemon|mac_event_bridge" | tr "\n" " ")
  w=$(echo "$o" | tr ' ' '\n' | grep -v '^$' | grep -v '^108099$' | grep -v '^108098$' | head -1)
  mm=$(echo "$m" | tr ' ' '\n' | grep -v '^$' | grep -v '^5093$' | grep -v '^5094$' | wc -l | tr -d ' ')
  if [ -n "$w" ] && [ "$mm" -ge 2 ]; then "$N" "[c2-liq 自检] C006 第二轮续期：Ohio [$o] Mac [$m]（$(date -u +%H:%MZ)），开始验收"; exit 0; fi
  sleep 120
done
"$N" "[c2-liq 自检] C006 07:30Z 仍未见完整第二轮续期：Ohio [$o] Mac [$m]"
