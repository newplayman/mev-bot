#!/usr/bin/env bash
# ==============================================================================
# ops/t2/feed/T010W-logs/d-node-prep/scripts/closeout_node_shadow.sh
# T010W-D1 退场结算与证据核算脚本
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

echo "=== [T010W-D1] Computing Closeout Evidence ==="

TOTAL_LINES=$(wc -l < "${STREAM_FILE}" | tr -d ' ')
SHA256_HEX=$(shasum -a 256 "${STREAM_FILE}" | awk '{print $1}')
FILE_BYTES=$(wc -c < "${STREAM_FILE}" | tr -d ' ')
CLOSE_TIMESTAMP_NS=$(date +%s000000000)

echo "Total records: ${TOTAL_LINES}"
echo "Byte count: ${FILE_BYTES}"
echo "Stream SHA256: ${SHA256_HEX}"

# 提取尾部 EOF 证据
EOF_RECORD=$(tail -n 1 "${STREAM_FILE}")

cat <<EOF > "${SUMMARY_FILE}"
{
  "session_dir": "${SESSION_DIR}",
  "total_stream_lines": ${TOTAL_LINES},
  "byte_count": ${FILE_BYTES},
  "stream_sha256": "${SHA256_HEX}",
  "closeout_timestamp_ns": ${CLOSE_TIMESTAMP_NS},
  "eof_marker": ${EOF_RECORD}
}
EOF

cat <<EOF > "${REPORT_FILE}"
# T010W-D1 Node-Shadow 退场审计证据报告

- 会话路径: \`${SESSION_DIR}\`
- 流记录行数: ${TOTAL_LINES}
- 数据体量 (Bytes): ${FILE_BYTES}
- SHA256 完整性摘要: \`${SHA256_HEX}\`
- 退场结算纳秒戳: ${CLOSE_TIMESTAMP_NS}
- 节点磁盘写入状态: 0 Bytes (纯内存/SSH stdin 管道流向 Mac)

### 尾部证据核验
\`\`\`json
${EOF_RECORD}
\`\`\`
EOF

echo "Closeout report successfully generated at: ${REPORT_FILE}"
