#!/bin/sh
set -eu
# Usage: sh pid-guard.sh PID TASK [DONE|BLOCKED]
pid="$1"
task="$2"
label="${3:-DONE}"
case "$pid" in ''|*[!0-9]*) exit 2;; esac
case "$label" in DONE|BLOCKED) ;; *) exit 2;; esac
until ! kill -0 "$pid" 2>/dev/null; do sleep 30; done
notify='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify'
attempt=0
until "$notify" "[$label] $task 执行器PID ${pid}已退出，待二级验收（15分钟内）；独立PID守护通知。"; do
    attempt=$((attempt + 1))
    [ "$attempt" -lt 3 ] || exit 1
    sleep 5
done
