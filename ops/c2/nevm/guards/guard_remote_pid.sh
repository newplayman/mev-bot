#!/bin/bash
# fail-closed remote-PID guard. usage: guard_remote_pid.sh <ssh-host> <pid> <cmdline-substring> <label> <max-hours>
# checks /proc/<pid>/cmdline on the remote (no pgrep -f: it self-matches the ssh bash -c line and never exits).
# rc: 0 alive+matches; 1 gone/mismatch -> [DONE]; ssh failure x6 in a row -> [BLOCKED]; past max-hours -> [BLOCKED].
H="$1"; PID="$2"; PAT="$3"; LABEL="$4"; MAXH="${5:-24}"
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
START=$(date +%s); FAILS=0
while true; do
  ssh -o ConnectTimeout=20 -o BatchMode=yes "$H" "tr '\\0' ' ' < /proc/$PID/cmdline 2>/dev/null | grep -qF -- '$PAT'"
  rc=$?
  if [ $rc -eq 1 ]; then T2_NAME=cnevm "$N" "[DONE] $LABEL 作业(PID $PID)已退出,待c2-nevm验收"; exit 0; fi
  if [ $rc -eq 0 ]; then FAILS=0; else FAILS=$((FAILS+1)); fi
  if [ $FAILS -ge 6 ]; then T2_NAME=cnevm "$N" "[BLOCKED] $LABEL 守护连续6次无法ssh $H(rc=$rc),作业状态未知"; exit 2; fi
  if [ $(( $(date +%s) - START )) -gt $((MAXH*3600)) ]; then T2_NAME=cnevm "$N" "[BLOCKED] $LABEL 守护超过${MAXH}h仍未见作业退出,请核对"; exit 3; fi
  sleep 300
done
