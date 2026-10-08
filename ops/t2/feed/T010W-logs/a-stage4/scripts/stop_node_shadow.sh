#!/usr/bin/env bash
# ==============================================================================
# ops/t2/feed/T010W-logs/a-stage4/scripts/stop_node_shadow.sh
# T010W-A4 只读前向 Node-Shadow 平滑停止脚本 (REVIEWABLE / 待主脑排程)
# ==============================================================================
set -euo pipefail

SESSION_DIR="${1:-}"

if [ -z "${SESSION_DIR}" ]; then
    echo "Usage: $0 <path_to_session_dir>"
    exit 1
fi

PID_FILE="${SESSION_DIR}/node_shadow.pid"

if [ ! -f "${PID_FILE}" ]; then
    echo "Error: PID file ${PID_FILE} not found. Process may not be running."
    exit 2
fi

SHADOW_PID=$(cat "${PID_FILE}")

if ! ps -p "${SHADOW_PID}" > /dev/null 2>&1; then
    echo "Warning: Process ${SHADOW_PID} is not running. Removing stale PID file."
    rm -f "${PID_FILE}"
    exit 0
fi

echo "Sending SIGTERM to Node-Shadow process ${SHADOW_PID}..."
kill -TERM "${SHADOW_PID}"

# 等待平滑退出 (最多等待 15 秒)
WAIT_SECS=0
while ps -p "${SHADOW_PID}" > /dev/null 2>&1; do
    sleep 1
    WAIT_SECS=$((WAIT_SECS + 1))
    if [ "${WAIT_SECS}" -ge 15 ]; then
        echo "Process did not terminate within 15 seconds. Sending SIGKILL..."
        kill -KILL "${SHADOW_PID}" || true
        break
    fi
done

rm -f "${PID_FILE}"
echo "Node-Shadow process ${SHADOW_PID} terminated gracefully."
