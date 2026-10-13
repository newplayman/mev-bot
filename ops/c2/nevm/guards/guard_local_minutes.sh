#!/bin/bash
set -u
PID="$1"; LABEL="$2"; MINUTES="${3:-20}"; START=$(date +%s)
N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
while kill -0 "$PID" 2>/dev/null; do
  if [ $(( $(date +%s) - START )) -ge $((MINUTES*60)) ]; then
    kill -TERM "$PID" 2>/dev/null || true
    T2_NAME=cnevm "$N" "[BLOCKED] $LABEL 达${MINUTES}min短单上限,已停止本线执行器PID$PID,待核已有产物"
    exit 3
  fi
  sleep 30
done
T2_NAME=cnevm "$N" "[DONE] $LABEL 执行器已退出,待c2-nevm验收"
