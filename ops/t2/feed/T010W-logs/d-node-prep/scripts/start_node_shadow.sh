#!/usr/bin/env bash
# ==============================================================================
# ops/t2/feed/T010W-logs/d-node-prep/scripts/start_node_shadow.sh
# T010W-D1 只读前向 8548 Node-Shadow 最小采集启动脚本 (REVIEWABLE / 待主脑排程)
# 
# 强制纪律与执行规范：
# 1. 本脚本为 REVIEWABLE 阶段待主脑排程制品，本批在开发环境严禁直接联网执行上线！
# 2. 节点端 0 文件写：节点端临时 helper 仅通过 SSH stdin/mem 内运行 nice 19，不写节点磁盘任何文件，不启动系统服务。
# 3. 数据流纯 stdout JSONL 管道回流至 Mac 外置盘，stderr 打印脱敏计数日志。
# 4. 仅限连接本地 Nitro 8548 单 WebSocket (ws://127.0.0.1:8548)，严禁外部 RPC、官方 feed 或代理。
# 5. 启动前强制核验根盘使用率 < 85%，超限直接 exit 85 拒绝启动。
# 6. Mac launcher 记录实际后台 PID 与 identity，支持精确 stop 与退场 EOF 证据审计。
# ==============================================================================
set -euo pipefail

NODE_SSH_HOST="${NODE_SSH_HOST:-node-shadow}"
NODE_WS_URL="${NODE_WS_URL:-ws://127.0.0.1:8548}"
JOB_RUN_DIR="${JOB_RUN_DIR:-/Volumes/My Passport/Local-Migrations/jobs2/node_shadow_runs}"
SESSION_TAG="$(date -u +'%Y%m%dT%H%M%SZ')"
SESSION_DIR="${JOB_RUN_DIR}/session_${SESSION_TAG}"
PID_FILE="${SESSION_DIR}/node_shadow.pid"
LOG_FILE="${SESSION_DIR}/node_shadow.log"
ARTIFACT_DIR="${SESSION_DIR}/artifacts"
STREAM_FILE="${ARTIFACT_DIR}/node_stream.jsonl"

echo "=== [T010W-D1] Node-Shadow Preflight Checks ==="

# 0. 检查是否在主脑授权排程模式下
if [ "${SCHEDULED_BY_BRAIN:-0}" != "1" ]; then
    echo "ERROR: [UNAUTHORIZED_EXECUTION] SCHEDULED_BY_BRAIN != 1."
    echo "This script is for BRAIN SCHEDULER ONLY and must not be run manually in local dev environment."
    exit 99
fi

# 1. 检查根盘空间护栏 (< 85%)
DISK_USED_PCT=$(df -P / | awk 'NR==2 {gsub("%",""); print $5}')
echo "Current root disk usage: ${DISK_USED_PCT}% (Threshold: 85%)"
if [ "${DISK_USED_PCT}" -ge 85 ]; then
    echo "ERROR: [ROOT_DISK_CAPACITY_GUARD] Root disk usage ${DISK_USED_PCT}% >= 85%. Aborting startup."
    exit 85
fi

# 2. 严格核验 WebSocket 端点 (仅限 127.0.0.1/localhost:8548)
case "${NODE_WS_URL}" in
    ws://127.0.0.1:8548*|ws://localhost:8548*)
        echo "WebSocket Endpoint validated: ${NODE_WS_URL} (Local Nitro 8548 Only)"
        ;;
    *)
        echo "ERROR: [STRICT_DISCIPLINE_VIOLATION] Disallowed endpoint '${NODE_WS_URL}'."
        echo "Only local nitro ws://127.0.0.1:8548 is permitted. Official feeds and external RPC are strictly forbidden."
        exit 86
        ;;
esac

# 3. 初始化 Mac 外置盘产物目录 (节点端 0 落盘)
mkdir -p "${ARTIFACT_DIR}"
echo "Mac session directory initialized: ${SESSION_DIR}"

CMD="ssh -o BatchMode=yes \"${NODE_SSH_HOST}\" \"nice -n 19 python3 -u - --mode live_ws --ws-url '${NODE_WS_URL}' --stream-stdout\" < tools/shadow/w3leg_node_adapter.py > \"${STREAM_FILE}\" 2> \"${LOG_FILE}\""

echo "Reviewable Launch Pipeline Command:"
echo "----------------------------------------------------------------------"
echo "${CMD}"
echo "----------------------------------------------------------------------"

if [ "${EXECUTE_LIVE_LAUNCH:-0}" != "1" ]; then
    echo "STATUS: [REVIEWABLE_READY] Startup command prepared for brain scheduler. Execution withheld in Mac dev environment."
    exit 0
fi

echo "Launching node-shadow helper in-memory (nice 19, zero-disk-write on remote)..."
eval "${CMD} &"

LAUNCHER_PID=$!
echo "${LAUNCHER_PID}" > "${PID_FILE}"

echo "Node-Shadow streaming launcher started with PID: ${LAUNCHER_PID}"
echo "Mac stream output destination: ${STREAM_FILE}"
echo "Mac log destination: ${LOG_FILE}"
