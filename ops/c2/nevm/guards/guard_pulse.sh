#!/bin/bash
# DEPRECATED 10/12: fail-open (pgrep -f self-matches the ssh bash -c line, never exits). Use guards/guard_remote_pid.sh
# waits for U26D pulse census to exit (rc 0 = running; rc 1 = gone; rc 255 = ssh failure -> keep waiting)
while true; do
  ssh -o ConnectTimeout=20 u26d 'pgrep -f "plan pulse_plan.json" >/dev/null'
  rc=$?
  [ $rc -eq 1 ] && break
  sleep 300
done
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] PulseChain 次级普查作业已退出，待c2-nevm验收(U26D pulse_data)"
