#!/bin/bash
# DEPRECATED 10/12: fail-open (pgrep -f self-matches the ssh bash -c line, never exits). Use guards/guard_remote_pid.sh
# waits for U26D base2 nc_launch to exit (ssh rc 0 = still running; rc 1 = gone; rc 255 = ssh failure -> keep waiting)
while true; do
  ssh -o ConnectTimeout=20 u26d 'pgrep -f "plan base2_plan.json" >/dev/null'
  rc=$?
  [ $rc -eq 1 ] && break
  sleep 300
done
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] base2 补窗作业已退出，待c2-nevm验收(看U26D base2_data)"
