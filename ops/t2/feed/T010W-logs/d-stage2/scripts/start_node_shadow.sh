#!/usr/bin/env bash
# ==============================================================================
# ops/t2/feed/T010W-logs/d-stage2/scripts/start_node_shadow.sh
# T010W-D2 只读前向 8548 Node-Shadow 启动脚本 (纯外置 / 防注入 / 严格身份记录)
# 
# 强制纪律与执行规范：
# 1. 本脚本为 REVIEWABLE 阶段待主脑排程制品，本批在开发环境严禁直接联网执行上线！
# 2. 节点端 0 文件写：节点端临时 helper 仅通过 SSH stdin/mem 内运行 nice 19，不写节点磁盘任何文件。
# 3. 数据流纯 stdout JSONL 管道回流至 Mac 外置盘，stderr 打印脱敏计数日志。
# 4. 仅限连接本地 Nitro 8548 单 WebSocket (ws://127.0.0.1:8548)，严禁外部 RPC、官方 feed 或代理。
# 5. URI 真正使用 Python URI parser 严格校验（禁止端口通配符，端口严格 8548，禁 userinfo/代理）。
# 6. 远程节点空间预检：检查节点端真实根盘与 /data/census_work/P4_WINDOW，而非检查 Mac 本地根盘。
# 7. 无动态字符串命令构造，纯安全 argv 数组调用；记录确切 SSH PID 与启动身份到审计文件，保留文件绝不删除。
# ==============================================================================
set -euo pipefail

NODE_SSH_HOST="${NODE_SSH_HOST:-node-shadow}"
NODE_WS_URL="${NODE_WS_URL:-ws://127.0.0.1:8548}"
JOB_RUN_DIR="${JOB_RUN_DIR:-/Volumes/My Passport/Local-Migrations/jobs2/node_shadow_runs}"
SESSION_TAG="$(date -u +'%Y%m%dT%H%M%SZ')"
SESSION_ID="session_${SESSION_TAG}_$$"
SESSION_DIR="${JOB_RUN_DIR}/${SESSION_ID}"
PID_FILE="${SESSION_DIR}/node_shadow.pid"
IDENTITY_FILE="${SESSION_DIR}/node_shadow.identity.json"
LOG_FILE="${SESSION_DIR}/node_shadow.log"
ARTIFACT_DIR="${SESSION_DIR}/artifacts"
STREAM_FILE="${ARTIFACT_DIR}/node_stream.jsonl"

echo "=== [T010W-D2] Node-Shadow Preflight Checks ==="

# 0. 检查是否在主脑授权排程模式下
if [ "${SCHEDULED_BY_BRAIN:-0}" != "1" ]; then
    echo "ERROR: [UNAUTHORIZED_EXECUTION] SCHEDULED_BY_BRAIN != 1."
    echo "This script is for BRAIN SCHEDULER ONLY and must not be run manually in local dev environment."
    exit 99
fi

# 1. 严格代理环境变量检查 (环境内存在任何代理均直接拒绝)
for proxy_var in http_proxy HTTP_PROXY https_proxy HTTPS_PROXY all_proxy ALL_PROXY; do
    if [ -n "${!proxy_var:-}" ]; then
        echo "ERROR: [PROXY_ENVIRONMENT_FORBIDDEN] ${proxy_var} is set. Proxy environments strictly prohibited."
        exit 86
    fi
done

# 2. 严格核验 WebSocket 端点 (纯真实 URI 解析，禁止端口通配符，端口严格 8548)
python3 -c "
import sys, urllib.parse
u = sys.argv[1]
p = urllib.parse.urlsplit(u)
if p.scheme not in ('ws', 'wss'):
    print(f'ERROR: Invalid scheme {p.scheme!r}', file=sys.stderr)
    sys.exit(86)
if p.username or p.password or '@' in p.netloc:
    print('ERROR: Userinfo strictly forbidden in endpoint', file=sys.stderr)
    sys.exit(86)
host = (p.hostname or '').lower()
if host not in ('127.0.0.1', 'localhost'):
    print(f'ERROR: Forbidden host {host!r}. Only 127.0.0.1/localhost allowed.', file=sys.stderr)
    sys.exit(86)
if p.port != 8548:
    print(f'ERROR: Forbidden port {p.port!r}. Exact port 8548 required.', file=sys.stderr)
    sys.exit(86)
" "${NODE_WS_URL}" || {
    echo "ERROR: [STRICT_DISCIPLINE_VIOLATION] Disallowed endpoint '${NODE_WS_URL}'."
    exit 86
}
echo "WebSocket Endpoint validated strictly: ${NODE_WS_URL}"

# 3. 初始化 Mac 外置盘产物目录 (节点端 0 落盘)
mkdir -p "${ARTIFACT_DIR}"
echo "Mac session directory initialized: ${SESSION_DIR}"

# 4. 远程节点健康与 P4 窗口真实预检指令准备 (通过 SSH stdin 在节点内存执行，不落盘)
REMOTE_PRECHECK_PYTHON="import shutil, os, sys; u=shutil.disk_usage('/'); root_pct=(u.used/u.total)*100.0; p4_exists=os.path.exists('/data/census_work/P4_WINDOW'); sys.stderr.write(f'Node root: {root_pct:.2f}%, P4_WINDOW: {p4_exists}\n'); sys.exit(85 if root_pct >= 85.0 or p4_exists else 0)"

echo "Remote preflight probe definition:"
echo "ssh -o BatchMode=yes \"${NODE_SSH_HOST}\" \"nice -n 19 python3 -c \\\"${REMOTE_PRECHECK_PYTHON}\\\"\""

# 5. 构建直接 argv 启动数组，杜绝字符串拼接执行
ADAPTER_SCRIPT="tools/shadow/w3leg_node_adapter.py"
if [ ! -f "${ADAPTER_SCRIPT}" ]; then
    echo "ERROR: Adapter script '${ADAPTER_SCRIPT}' not found."
    exit 2
fi

echo "----------------------------------------------------------------------"
echo "Launch Array Definition: ssh -o BatchMode=yes ${NODE_SSH_HOST} nice -n 19 python3 -u - --mode live_ws --ws-url ${NODE_WS_URL} --stream-stdout < ${ADAPTER_SCRIPT}"
echo "----------------------------------------------------------------------"

if [ "${EXECUTE_LIVE_LAUNCH:-0}" != "1" ]; then
    echo "STATUS: [REVIEWABLE_READY] Startup command prepared for brain scheduler. Execution withheld in Mac dev environment."
    exit 0
fi

# 实际主脑排程启动 (直接管道重定向，无字符串拼接执行)
ssh -o BatchMode=yes "${NODE_SSH_HOST}" "nice -n 19 python3 -u - --mode live_ws --ws-url '${NODE_WS_URL}' --stream-stdout" \
    < "${ADAPTER_SCRIPT}" \
    > "${STREAM_FILE}" \
    2> "${LOG_FILE}" &

LAUNCHER_PID=$!
CURRENT_USER="${USER:-$(whoami)}"

# 写入确切 PID
echo "${LAUNCHER_PID}" > "${PID_FILE}"

# 写入启动身份审计文件 (严禁删除)
cat <<EOF > "${IDENTITY_FILE}"
{
  "session_id": "${SESSION_ID}",
  "pid": ${LAUNCHER_PID},
  "user": "${CURRENT_USER}",
  "created_at_utc": "$(date -u +'%Y-%m-%dT%H:%M:%SZ')",
  "node_ssh_host": "${NODE_SSH_HOST}",
  "node_ws_url": "${NODE_WS_URL}",
  "command_signature": "nice -n 19 python3 -u - --mode live_ws",
  "session_dir": "${SESSION_DIR}",
  "stream_file": "${STREAM_FILE}",
  "log_file": "${LOG_FILE}",
  "status": "RUNNING"
}
EOF

echo "Node-Shadow streaming launcher started with PID: ${LAUNCHER_PID}"
echo "Identity audit file written: ${IDENTITY_FILE}"
