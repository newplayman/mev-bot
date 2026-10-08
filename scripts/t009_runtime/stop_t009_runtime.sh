#!/usr/bin/env bash
# stop_t009_runtime.sh -- Gracefully terminate T009 Shadowfill Runtime
set -euo pipefail

BASE_DIR="/data/census_work/T009_shadowfill"
PID_FILE="${BASE_DIR}/runtime.pid"

if [ ! -f "${PID_FILE}" ]; then
    echo "No active T009 runtime PID file found."
    exit 0
fi

PID=$(cat "${PID_FILE}")
if ps -p "${PID}" > /dev/null 2>&1; then
    echo "Sending SIGTERM to T009 Shadowfiller PID ${PID}..."
    kill -15 "${PID}"
    # Wait up to 10 seconds for graceful shutdown and jsonl flush
    for i in {1..10}; do
        if ! ps -p "${PID}" > /dev/null 2>&1; then
            echo "Process ${PID} stopped successfully."
            break
        fi
        sleep 1
    done
    if ps -p "${PID}" > /dev/null 2>&1; then
        echo "Process did not terminate gracefully; sending SIGKILL..."
        kill -9 "${PID}"
    fi
else
    echo "Process ${PID} is not running."
fi

rm -f "${PID_FILE}"
echo "Stop complete."
