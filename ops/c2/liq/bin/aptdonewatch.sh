#!/bin/bash
# Poll new box every 60s (read-only) until no apt/dpkg/unattended processes remain; notify once. Stop 09:00Z.
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
END=$(date -j -u -f %Y-%m-%dT%H:%M:%S 2026-10-12T09:00:00 +%s)
while [ "$(date -u +%s)" -lt "$END" ]; do
  c=$(ssh -i ~/.ssh/aws-rh.pem -o ConnectTimeout=8 -o BatchMode=yes ubuntu@18.188.1.151 'pgrep -c "unattended|dpkg|apt"; tail -1 /var/log/unattended-upgrades/unattended-upgrades.log | cut -c1-120' 2>/dev/null)
  n=$(echo "$c" | head -1)
  if [ "$n" = "0" ]; then "$N" "[c2-liq 自检] 新机 unattended-upgrades 已结束（$(date -u +%H:%MZ)）：$(echo "$c" | tail -1)"; exit 0; fi
  sleep 60
done
