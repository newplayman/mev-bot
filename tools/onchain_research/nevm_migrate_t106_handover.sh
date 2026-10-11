#!/bin/bash
# Compatibility entrypoint; Python pins PID, PPID, start time, state, and command.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
MODE=${1:---dry-run}
RUNNER=${2:?runner PID required}
LAUNCHER=${3:?launcher PID required}
CHILD=${4:?current child PID required}
MAX_WAIT=${5:-7200}
exec python3 "$HERE/nevm_migrate_t106_handover.py" "$MODE" "$RUNNER" "$LAUNCHER" "$CHILD" --max-wait "$MAX_WAIT"
