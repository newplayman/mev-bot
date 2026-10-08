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
BUNDLE_FILE="${SESSION_DIR}/node_shadow.stdin_bundle.pydata"
POOL_WHITELIST_FILE="${POOL_WHITELIST_FILE:-}"

echo "=== [T010W-D2] Node-Shadow Preflight Checks ==="

case "${NODE_SSH_HOST}" in ''|-*|*[!A-Za-z0-9._-]*) echo "ERROR: [INVALID_SSH_HOST]"; exit 86;; esac

# 0. 检查是否在主脑授权排程模式下
if [ "${SCHEDULED_BY_BRAIN:-0}" != "1" ]; then
    echo "ERROR: [UNAUTHORIZED_EXECUTION] SCHEDULED_BY_BRAIN != 1."
    echo "This script is for BRAIN SCHEDULER ONLY and must not be run manually in local dev environment."
    exit 99
fi

if [ "${NODE_WS_URL}" != "ws://127.0.0.1:8548" ] && [ "${NODE_WS_URL}" != "ws://localhost:8548" ]; then
    echo "ERROR: [INVALID_WS_ENDPOINT] only the exact local 8548 endpoint is permitted."; exit 86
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

echo "Remote preflight runs through SSH stdin; adapter bytes remain in process memory."
if [ "${EXECUTE_LIVE_LAUNCH:-0}" = "1" ]; then
    if [ -z "${POOL_WHITELIST_FILE}" ] || [ ! -f "${POOL_WHITELIST_FILE}" ]; then
        echo "ERROR: [FORMAL_POOL_WHITELIST_FILE_REQUIRED]"; exit 86
    fi
    ACTUAL_WL_SHA="$(shasum -a 256 "${POOL_WHITELIST_FILE}" | awk '{print $1}')"
    EXPECTED_WL_SHA="73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308"
    if [ "${ACTUAL_WL_SHA}" != "${EXPECTED_WL_SHA}" ]; then
        echo "ERROR: [POOL_WHITELIST_SHA256_MISMATCH] ${ACTUAL_WL_SHA}"; exit 86
    fi
    printf '%s\n' "${REMOTE_PRECHECK_PYTHON}" | ssh -o BatchMode=yes "${NODE_SSH_HOST}" "python3 -c 'import sys; exec(sys.stdin.read())'" || {
        echo "ERROR: [NODE_PREFLIGHT_FAILED]"; exit 85;
    }
fi

# 5. 构建直接 argv 启动数组，杜绝字符串拼接执行
ADAPTER_SCRIPT="tools/shadow/w3leg_node_adapter.py"
if [ ! -f "${ADAPTER_SCRIPT}" ]; then
    echo "ERROR: Adapter script '${ADAPTER_SCRIPT}' not found."
    exit 2
fi

echo "----------------------------------------------------------------------"
echo "Launch Array Definition: ssh argv + stdin adapter, nice 19, max-duration 1800s, formal whitelist required"
echo "----------------------------------------------------------------------"

if [ "${EXECUTE_LIVE_LAUNCH:-0}" != "1" ]; then
    echo "STATUS: [REVIEWABLE_READY] Startup command prepared for brain scheduler. Execution withheld in Mac dev environment."
    exit 0
fi

# Bundle adapter source plus the pinned formal input into a Mac-side audit file.
# SSH receives it on stdin; the node reads bytes in memory and creates no files.
cat "${ADAPTER_SCRIPT}" > "${BUNDLE_FILE}"
printf '\n#--W3LEG-WHITELIST--\n' >> "${BUNDLE_FILE}"
cat "${POOL_WHITELIST_FILE}" >> "${BUNDLE_FILE}"
REMOTE_BOOTSTRAP='import os,sys; d=sys.stdin.buffer.read(); m=b"\n#--W3LEG-WHITELIST--\n"; s,w=d.split(m,1); os.environ["W3LEG_POOL_WHITELIST_JSON"]=w.decode("utf-8"); exec(compile(s,"<stdin>","exec"),{"__name__":"__main__"})'

# 实际主脑排程启动 (argv + stdin；SSH remote command 只含经白名单验证的固定值)
ssh -o BatchMode=yes "${NODE_SSH_HOST}" "nice -n 19 python3 -u -c '${REMOTE_BOOTSTRAP}' --mode live_ws --ws-url ${NODE_WS_URL} --pool-whitelist-stdin --max-duration-s 1800 --session-id ${SESSION_ID} --stream-stdout" \
    < "${BUNDLE_FILE}" \
    > "${STREAM_FILE}" \
    2> "${LOG_FILE}" &

LAUNCHER_PID=$!
CURRENT_USER="$(ps -p "${LAUNCHER_PID}" -o user= 2>/dev/null | awk '{$1=$1; print}' || true)"
PROCESS_STARTED="$(ps -p "${LAUNCHER_PID}" -o lstart= 2>/dev/null | sed 's/^ *//;s/ *$//' || true)"
PROCESS_COMMAND="$(ps -p "${LAUNCHER_PID}" -o command= 2>/dev/null | sed 's/^ *//;s/ *$//' || true)"

# 写入确切 PID
echo "${LAUNCHER_PID}" > "${PID_FILE}"

# Write exact process identity using JSON encoding; retain the record even on early exit.
python3 - "${IDENTITY_FILE}" "${SESSION_ID}" "${LAUNCHER_PID}" "${CURRENT_USER}" "${PROCESS_STARTED}" "${PROCESS_COMMAND}" "${NODE_SSH_HOST}" "${NODE_WS_URL}" "${SESSION_DIR}" "${STREAM_FILE}" "${LOG_FILE}" <<'PY'
import json, sys, time
(path, session_id, pid, owner, started, command, host, url,
 session_dir, stream_file, log_file) = sys.argv[1:]
status = "RUNNING" if owner and started and command else "EARLY_EXIT_OR_IDENTITY_UNAVAILABLE"
with open(path, "w", encoding="utf-8") as f:
    json.dump({"session_id": session_id, "pid": int(pid), "user": owner,
               "created_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "process_owner": owner, "process_started": started,
               "process_command": command, "node_ssh_host": host,
               "node_ws_url": url, "command_signature": "exact SSH launcher argv",
               "session_dir": session_dir, "stream_file": stream_file,
               "log_file": log_file, "status": status}, f, indent=2)
    f.write("\n")
PY

echo "Node-Shadow streaming launcher started with PID: ${LAUNCHER_PID}"
echo "Identity audit file written: ${IDENTITY_FILE}"
echo "Stdin bundle retained: ${BUNDLE_FILE}"
