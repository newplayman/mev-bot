#!/bin/bash
# polls U26D ba job; notifies c2-nevm when it exits
while true; do
  r=$(ssh -o ConnectTimeout=10 u26d 'kill -0 1961401 2>/dev/null && echo up || echo down' 2>/dev/null)
  [ "$r" = "down" ] && break
  sleep 120
done
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] NC2-HYPEREVM(U26D 1961401 6h census) 已退出,待二级验收 mon_data/hl_data"
