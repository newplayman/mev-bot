#!/usr/bin/env bash
# ==============================================================================
# ops/t2/feed/T010W-logs/d-stage2/scripts/closeout_node_shadow.sh
# T010W-D2 退场结算与证据核算脚本 (动态指标 / 零硬编码定性结论 / 完整哈希审计)
# ==============================================================================
set -euo pipefail

SESSION_DIR="${1:-}"

if [ -z "${SESSION_DIR}" ]; then
    echo "Usage: $0 <session_directory>"
    exit 1
fi

STREAM_FILE="${SESSION_DIR}/artifacts/node_stream.jsonl"
REPORT_FILE="${SESSION_DIR}/CLOSEOUT_REPORT_CN.md"
SUMMARY_FILE="${SESSION_DIR}/CLOSEOUT_SUMMARY.json"

if [ ! -f "${STREAM_FILE}" ]; then
    echo "ERROR: Stream file '${STREAM_FILE}' not found."
    exit 2
fi

echo "=== [T010W-D2] Computing Closeout Evidence ==="

TOTAL_LINES=$(wc -l < "${STREAM_FILE}" | tr -d ' ')
SHA256_HEX=$(shasum -a 256 "${STREAM_FILE}" | awk '{print $1}')
FILE_BYTES=$(wc -c < "${STREAM_FILE}" | tr -d ' ')
CLOSE_TIMESTAMP_NS=$(date +%s000000000)

echo "Total records: ${TOTAL_LINES}"
echo "Byte count: ${FILE_BYTES}"
echo "Stream SHA256: ${SHA256_HEX}"

# 提取尾部 EOF 证据
EOF_RECORD=$(tail -n 1 "${STREAM_FILE}")

# 动态提取各事件分类计数 (禁止写死)
HEAD_COUNT=$(grep -c '"type": "CANONICAL_HEAD"' "${STREAM_FILE}" || true)
LOG_COUNT=$(grep -c '"type": "FILTERED_LOG"' "${STREAM_FILE}" || true)
EOF_COUNT=$(grep -c '"type": "CLOSEOUT_EOF"' "${STREAM_FILE}" || true)
PID_PRESENT=false
IDENTITY_PRESENT=false
[ -f "${SESSION_DIR}/node_shadow.pid" ] && PID_PRESENT=true
[ -f "${SESSION_DIR}/node_shadow.identity.json" ] && IDENTITY_PRESENT=true
if [ "${PID_PRESENT}" = true ] && [ "${IDENTITY_PRESENT}" = true ]; then
    AUDIT_STATUS="PID_AND_IDENTITY_PRESENT"
else
    AUDIT_STATUS="PID_OR_IDENTITY_MISSING"
fi
if [ "${EOF_COUNT}" -eq 1 ]; then
    EOF_STATUS="ONE_CLOSEOUT_EOF_PRESENT"
else
    EOF_STATUS="CLOSEOUT_EOF_COUNT_${EOF_COUNT}"
fi
NODE_DISK_EVIDENCE="UNOBSERVED_BY_MAC_CLOSEOUT"

cat <<EOF > "${SUMMARY_FILE}"
{
  "session_dir": "${SESSION_DIR}",
  "total_stream_lines": ${TOTAL_LINES},
  "byte_count": ${FILE_BYTES},
  "stream_sha256": "${SHA256_HEX}",
  "closeout_timestamp_ns": ${CLOSE_TIMESTAMP_NS},
  "node_disk_write_observation": "${NODE_DISK_EVIDENCE}",
  "pid_identity_audit_status": "${AUDIT_STATUS}",
  "eof_status": "${EOF_STATUS}",
  "counts": {
    "canonical_heads": ${HEAD_COUNT},
    "filtered_logs": ${LOG_COUNT},
    "closeout_eofs": ${EOF_COUNT}
  },
  "eof_marker": ${EOF_RECORD}
}
EOF

cat <<EOF > "${REPORT_FILE}"
# T010W-D2 Node-Shadow 退场审计证据报告

- 会话路径: \`${SESSION_DIR}\`
- 流记录总行数: ${TOTAL_LINES}
  - CANONICAL_HEAD 计数: ${HEAD_COUNT}
  - FILTERED_LOG 计数: ${LOG_COUNT}
  - CLOSEOUT_EOF 计数: ${EOF_COUNT}
- 数据体量 (Bytes): ${FILE_BYTES}
- SHA256 完整性摘要: \`${SHA256_HEX}\`
- 退场结算纳秒戳: ${CLOSE_TIMESTAMP_NS}
- 节点磁盘写入观测: ${NODE_DISK_EVIDENCE} (Mac 端关闭流程无法读取节点文件计数)
- PID 与身份审计文件检查: ${AUDIT_STATUS}
- CLOSEOUT_EOF 判据: ${EOF_STATUS}

### 尾部证据核验
\`\`\`json
${EOF_RECORD}
\`\`\`
EOF

echo "Closeout report successfully generated at: ${REPORT_FILE}"
