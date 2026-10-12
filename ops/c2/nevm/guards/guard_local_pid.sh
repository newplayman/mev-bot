#!/bin/bash
# usage: guard_local_pid.sh <pid> <label> <max-hours>   (kill -0 is exact; no pattern matching)
PID="$1"; LABEL="$2"; MAXH="${3:-3}"; START=$(date +%s)
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
while kill -0 "$PID" 2>/dev/null; do
  if [ $(( $(date +%s) - START )) -gt $((MAXH*3600)) ]; then T2_NAME=cnevm "$N" "[BLOCKED] $LABEL 超过${MAXH}h未退出(PID $PID)"; exit 3; fi
  sleep 30
done
T2_NAME=cnevm "$N" "[DONE] $LABEL 执行器已退出,待c2-nevm验收"
