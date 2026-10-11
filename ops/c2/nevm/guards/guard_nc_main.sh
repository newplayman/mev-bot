#!/bin/bash
# polls the U26D NC main collector (orphaned after remote guard crash); notifies c2-nevm on exit
while true; do
  r=$(ssh -o ConnectTimeout=10 u26d 'kill -0 3804614 2>/dev/null && echo up || echo down' 2>/dev/null)
  [ "$r" = "down" ] && break
  sleep 120
done
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] NC 主 collector(U26D 3804614) 已退出,待二级做最终回存与验收(远端 guard 已崩,无自动回存)"
