#!/bin/bash
# usage: recwatch.sh <minutes>  — poll new box once/min for a running r046 recorder; notify on appear or timeout
M="${1:-15}"; N="/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"
for i in $(seq 1 "$M"); do
  P=$(ssh -i ~/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=10 ubuntu@18.188.1.151 'pgrep -f "recorder-pack/r040-rust-feed" | head -1' 2>/dev/null)
  [ -n "$P" ] && { "$N" "[CHECK] c2-liq：新机长录制已重起（sidecar PID $P），请核目录与文件增长"; exit 0; }
  sleep 60
done
"$N" "[CHECK] c2-liq：${M} min 内新机仍无长录制进程——需 c2 处理（ESCALATE 或亲自 root-launch）"
