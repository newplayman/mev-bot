#!/usr/bin/env bash
# ==============================================================================
# ops/t2/feed/T010W-logs/d-node-prep/scripts/stop_node_shadow.sh
# T010W-D1 只读前向 Node-Shadow 停止脚本
# ==============================================================================
set -euo pipefail

SESSION_DIR="${1:-}"

if [ -z "${SESSION_DIR}" ]; then
    echo "Usage: $0 <session_directory>"
    exit 1
fi

PID_FILE="${SESSION_DIR}/node_shadow.pid"

if [ ! -f "${PID_FILE}" ]; then
    echo "ERROR: PID file '${PID_FILE}' does not exist. Process may already be stopped."
    exit 2
fi

SHADOW_PID=$(cat "${PID_FILE}")

if kill -0 "${SHADOW_PID}" 2>/dev/null; then
    echo "Sending SIGTERM to Node-Shadow PID ${SHADOW_PID}..."
    kill -TERM "${SHADOW_PID}" || true
    
    # 优雅等待最多 10 秒
    for _ in $(seq 1 10); do
        if ! kill -0 "${SHADOW_PID}" 2>/dev/null; then
            break
        fi
        sleep 1
    done

    if kill -0 "${SHADOW_PID}" 2>/dev/null; then
        echo "Process did not terminate within 10s, sending SIGKILL..."
        kill -9 "${SHADOW_PID}" || true
    fi
    echo "Node-Shadow process ${SHADOW_PID} successfully stopped."
else
    echo "Process ${SHADOW_PID} is not running."
fi

rm -f "${PID_FILE}"
echo "PID file removed."
