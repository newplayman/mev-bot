#!/usr/bin/env bash
# ==============================================================================
# ops/t2/feed/T010W-logs/d-stage2/scripts/stop_node_shadow.sh
# T010W-D2 只读前向 Node-Shadow 停止脚本 (身份严格匹配 / 防 PID 复用误杀 / 保留审计文件)
# ==============================================================================
set -euo pipefail

SESSION_DIR="${1:-}"

if [ -z "${SESSION_DIR}" ]; then
    echo "Usage: $0 <session_directory>"
    exit 1
fi

PID_FILE="${SESSION_DIR}/node_shadow.pid"
IDENTITY_FILE="${SESSION_DIR}/node_shadow.identity.json"
STOPPED_FILE="${SESSION_DIR}/node_shadow.stopped.json"

if [ ! -f "${PID_FILE}" ] || [ ! -f "${IDENTITY_FILE}" ]; then
    echo "ERROR: [AUDIT_FILE_MISSING] PID file or identity file missing in '${SESSION_DIR}'."
    exit 2
fi

SHADOW_PID=$(cat "${PID_FILE}" | tr -d '[:space:]')
EXPECTED_USER=$(python3 -c "import json; print(json.load(open('${IDENTITY_FILE}'))['user'])")
EXPECTED_CMD_SIG=$(python3 -c "import json; print(json.load(open('${IDENTITY_FILE}'))['command_signature'])")

echo "=== [T010W-D2] Checking Node-Shadow Process Identity (PID: ${SHADOW_PID}) ==="

# 1. 检查进程是否存在
if ! kill -0 "${SHADOW_PID}" 2>/dev/null; then
    echo "STATUS: Process ${SHADOW_PID} is not running. Already terminated."
    cat <<EOF > "${STOPPED_FILE}"
{
  "stopped_at_utc": "$(date -u +'%Y-%m-%dT%H:%M:%SZ')",
  "pid": ${SHADOW_PID},
  "action": "ALREADY_TERMINATED",
  "audit": "PID_AUDIT_PRESERVED_NO_RM"
}
EOF
    echo "Audit recorded in ${STOPPED_FILE}. PID audit preserved (no rm)."
    exit 0
fi

# 2. 核验进程身份（防止 PID 复用导致误杀系统或生产进程）
PROC_INFO=$(ps -p "${SHADOW_PID}" -o user=,command= 2>/dev/null || echo "")
if [ -z "${PROC_INFO}" ]; then
    echo "Process terminated during inspection."
    exit 0
fi

PROC_USER=$(echo "${PROC_INFO}" | awk '{print $1}')
PROC_CMD=$(echo "${PROC_INFO}" | cut -d' ' -f2-)

echo "Active process inspection:"
echo "  PID: ${SHADOW_PID}"
echo "  User: ${PROC_USER} (Expected: ${EXPECTED_USER})"
echo "  Command: ${PROC_CMD}"

# 验证用户是否匹配
if [ "${PROC_USER}" != "${EXPECTED_USER}" ]; then
    echo "ERROR: [PID_REUSE_DETECTED_USER_MISMATCH] Process user '${PROC_USER}' does not match expected '${EXPECTED_USER}'."
    echo "Refusing to kill process ${SHADOW_PID} to protect unrelated services."
    exit 3
fi

# 验证命令行特征是否包含预期特征
case "${PROC_CMD}" in
    *w3leg_node_adapter*|*node_shadow*|*"${EXPECTED_CMD_SIG}"*)
        echo "Process identity verified successfully: belongs to this node-shadow session."
        ;;
    *)
        echo "ERROR: [PID_REUSE_DETECTED_CMD_MISMATCH] Process command '${PROC_CMD}' does not match shadow adapter."
        echo "Refusing to kill process ${SHADOW_PID} to prevent accidental termination of production services."
        exit 4
        ;;
esac

# 3. 发送 SIGTERM 终止进程
echo "Sending SIGTERM to verified Node-Shadow PID ${SHADOW_PID}..."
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
    kill -KILL "${SHADOW_PID}" || true
fi

echo "Node-Shadow process ${SHADOW_PID} stopped successfully."

# 4. 记录退场审计凭据，绝对禁止 rm/unlink/清理删除 PID 与 identity 文件！
cat <<EOF > "${STOPPED_FILE}"
{
  "stopped_at_utc": "$(date -u +'%Y-%m-%dT%H:%M:%SZ')",
  "pid": ${SHADOW_PID},
  "user": "${PROC_USER}",
  "command": "${PROC_CMD}",
  "action": "STOPPED_BY_IDENTITY_MATCH",
  "audit": "PID_AUDIT_PRESERVED_NO_RM"
}
EOF

echo "PID audit preserved at: ${PID_FILE}"
echo "Identity audit preserved at: ${IDENTITY_FILE}"
echo "Stop record generated at: ${STOPPED_FILE}"
