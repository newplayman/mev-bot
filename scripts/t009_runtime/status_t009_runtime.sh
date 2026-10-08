#!/usr/bin/env bash
# status_t009_runtime.sh -- Inspect running state, evaluations count and disk/health guards
set -euo pipefail

BASE_DIR="/data/census_work/T009_shadowfill"
PID_FILE="${BASE_DIR}/runtime.pid"
LOG_FILE="${BASE_DIR}/logs/runtime.log"
EVAL_FILE="${BASE_DIR}/evaluations.jsonl"

echo "=== T009 Shadowfill Runtime Status ==="
if [ -f "${PID_FILE}" ]; then
    PID=$(cat "${PID_FILE}")
    if ps -p "${PID}" > /dev/null 2>&1; then
        echo "Process: RUNNING (PID=${PID})"
        ps -o pid,ppid,ni,etime,%cpu,%mem,comm -p "${PID}"
    else
        echo "Process: STOPPED (Stale PID file ${PID})"
    fi
else
    echo "Process: NOT_RUNNING"
fi

if [ -f "${EVAL_FILE}" ]; then
    EVAL_COUNT=$(wc -l < "${EVAL_FILE}")
    echo "Evaluations JSONL Records: ${EVAL_COUNT}"
    echo "Last Record:"
    tail -n 1 "${EVAL_FILE}" || true
else
    echo "Evaluations JSONL Records: 0 (No file created yet)"
fi

echo "=== Recent Logs (last 10 lines) ==="
if [ -f "${LOG_FILE}" ]; then
    tail -n 10 "${LOG_FILE}"
else
    echo "No log file found."
fi
