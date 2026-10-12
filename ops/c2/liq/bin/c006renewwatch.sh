#!/bin/bash
# After 05:44Z, poll Ohio (read-only) every 120s: report whether a C006 watcher other than PID 91666 is running. Notify once on gap or on renewal; stop 08:00Z.
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
START=$(date -j -u -f %Y-%m-%dT%H:%M:%S 2026-10-12T05:44:30 +%s); END=$(date -j -u -f %Y-%m-%dT%H:%M:%S 2026-10-12T08:00:00 +%s)
while [ "$(date -u +%s)" -lt "$START" ]; do sleep 30; done
gap_sent=0
while [ "$(date -u +%s)" -lt "$END" ]; do
  p=$(ssh -i ~/.ssh/aws-rh.pem -o ConnectTimeout=8 -o BatchMode=yes ubuntu@18.188.1.151 'pgrep -f "c006-timed-autofire/watcher.py" | tr "\n" " "' 2>/dev/null)
  p2=$(echo "$p" | tr ' ' '\n' | grep -v '^91666$' | grep -v '^$' | head -1)
  if [ -n "$p2" ]; then "$N" "[c2-liq 自检] C006 守候已续期：新 watcher PID $p2（$(date -u +%H:%MZ)），开始验收"; exit 0; fi
  if [ $gap_sent -eq 0 ]; then "$N" "[c2-liq 自检] C006 守候断档：$(date -u +%H:%MZ) Ohio 无新 watcher（pgrep=[$p]）"; gap_sent=1; fi
  sleep 120
done
