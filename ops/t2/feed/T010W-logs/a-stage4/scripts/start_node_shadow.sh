#!/usr/bin/env bash
# ==============================================================================
# ops/t2/feed/T010W-logs/a-stage4/scripts/start_node_shadow.sh
# T010W-A4 只读前向 Node-Shadow 最小启动脚本模板 (REVIEWABLE / 待主脑排程)
# 
# 强制纪律说明：
# 1. 本脚本为 REVIEWABLE 阶段待排程制品，本批在开发环境严禁直接执行上线！
# 2. 仅允许连接本地 Nitro 8548 单 WebSocket (ws://127.0.0.1:8548)。
# 3. 严禁使用任何官方 Feed、外部公共 RPC 或代理绕过。
# 4. 强制执行 nice 19 最低调度优先级。
# 5. 启动前强制核验根盘使用率 < 85%，超限直接 exit 85 拒绝启动。
# 6. 大体积日志与产物只写入外置作业目录 (/Volumes/My Passport/Local-Migrations/jobs2/)。
# ==============================================================================
set -euo pipefail

# ---- 环境变量与路径定义 ----
NODE_WS_URL="${NODE_WS_URL:-ws://127.0.0.1:8548}"
JOB_RUN_DIR="${JOB_RUN_DIR:-/Volumes/My Passport/Local-Migrations/jobs2/node_shadow_runs}"
SESSION_TAG="$(date -u +'%Y%m%dT%H%M%SZ')"
SESSION_DIR="${JOB_RUN_DIR}/session_${SESSION_TAG}"
PID_FILE="${SESSION_DIR}/node_shadow.pid"
LOG_FILE="${SESSION_DIR}/node_shadow.log"
ARTIFACT_DIR="${SESSION_DIR}/artifacts"

echo "=== [T010W-A4] Node-Shadow Preflight Checks ==="

# 0. 检查是否在主脑授权排程模式下
if [ "${SCHEDULED_BY_BRAIN:-0}" != "1" ]; then
    echo "ERROR: [UNAUTHORIZED_EXECUTION] SCHEDULED_BY_BRAIN != 1."
    echo "This script is for BRAIN SCHEDULER ONLY and must not be run manually in local dev environment."
    exit 99
fi

# 1. 根盘空间护栏检查 (< 85%)
DISK_USED_PCT=$(df -P / | awk 'NR==2 {gsub("%",""); print $5}')
echo "Current root disk usage: ${DISK_USED_PCT}% (Threshold: 85%)"
if [ "${DISK_USED_PCT}" -ge 85 ]; then
    echo "ERROR: [ROOT_DISK_CAPACITY_GUARD] Root disk usage ${DISK_USED_PCT}% >= 85%. Aborting startup."
    exit 85
fi

# 2. 严禁外部/官方 feed 检测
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

# 3. 准备只读隔离目录
mkdir -p "${ARTIFACT_DIR}"
echo "Session directory initialized: ${SESSION_DIR}"

# 4. 以 nice 19 启动前向只读采集
echo "Starting read-only node shadow with nice 19..."
nice -n 19 python3 tools/shadow/w3leg_node_adapter.py \
    --mode "live_ws" \
    --ws-url "${NODE_WS_URL}" \
    --out-dir "${ARTIFACT_DIR}" \
    >> "${LOG_FILE}" 2>&1 &

SHADOW_PID=$!
echo "${SHADOW_PID}" > "${PID_FILE}"

echo "Node-Shadow daemon successfully started with PID: ${SHADOW_PID}"
echo "Artifact output destination: ${ARTIFACT_DIR}"
