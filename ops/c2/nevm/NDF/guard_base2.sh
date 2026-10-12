#!/bin/bash
# waits for U26D base2 nc_launch to exit, then notifies c2-nevm
while ssh -o ConnectTimeout=20 u26d 'pgrep -f "plan base2_plan.json" >/dev/null'; rc=$?; [ $rc -eq 0 ] || { [ $rc -eq 1 ] && false || true; }; do sleep 300; done
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] base2 补窗作业已退出，待c2-nevm验收(看U26D base2_data)"
