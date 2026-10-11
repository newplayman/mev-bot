#!/bin/sh
# Independent termination notifier. It never restarts or signals the recorder.
set -eu
if [ "$#" -lt 2 ]; then
  echo "usage: r046_guard.sh PID_FILE NOTIFY_EXECUTABLE [NOTIFY_ARG ...]" >&2
  exit 64
fi
pid_file=$1
shift
notify=$1
shift
case "$notify" in /*) ;; *) echo "notify executable must be an absolute path" >&2; exit 64;; esac
while [ ! -s "$pid_file" ]; do sleep 1; done
pid=$(cat "$pid_file")
case "$pid" in *[!0-9]*|'') echo "invalid recorder PID file" >&2; exit 65;; esac
while kill -0 "$pid" 2>/dev/null; do sleep 2; done
summary_file=$(dirname "$pid_file")/r046-run-summary.json
if [ -r "$summary_file" ] && grep -Eq '"status"[[:space:]]*:[[:space:]]*"COMPLETE"' "$summary_file"; then
  exit 0
fi
exec "$notify" "$@" "R046 recorder process $pid exited; inspect r046-run-summary.json before action"
