#!/usr/bin/env bash
# ==============================================================================
# ops/t2/feed/T010W-logs/a-stage4/scripts/closeout_node_shadow.sh
# T010W-A4 观测会话归档与裁决结账脚本 (REVIEWABLE / 待主脑排程)
# ==============================================================================
set -euo pipefail

SESSION_DIR="${1:-}"

if [ -z "${SESSION_DIR}" ]; then
    echo "Usage: $0 <path_to_session_dir>"
    exit 1
fi

ARTIFACT_DIR="${SESSION_DIR}/artifacts"
SUMMARY_FILE="${SESSION_DIR}/CLOSEOUT_SUMMARY.json"
MARKDOWN_FILE="${SESSION_DIR}/CLOSEOUT_REPORT_CN.md"

echo "=== [T010W-A4] Closeout & Artifact Archival for ${SESSION_DIR} ==="

if [ ! -d "${ARTIFACT_DIR}" ]; then
    echo "Error: Artifact directory ${ARTIFACT_DIR} does not exist."
    exit 2
fi

CANDIDATES_JSONL="${ARTIFACT_DIR}/candidates.jsonl"
if [ ! -f "${CANDIDATES_JSONL}" ]; then
    echo "Warning: candidates.jsonl not found in ${ARTIFACT_DIR}. Generating empty closeout marker."
    echo '{"status": "NO_CANDIDATE_DATA", "records": 0}' > "${SUMMARY_FILE}"
    exit 0
fi

# 调用独立裁决工具生成客观结账报告
echo "Evaluating candidates with w3leg_gate_verdict..."
python3 tools/shadow/w3leg_gate_verdict.py \
    --input "${CANDIDATES_JSONL}" \
    --duration 1800.0 \
    --out "${SUMMARY_FILE}" > "${MARKDOWN_FILE}"

echo "Closeout evaluation complete."
echo "Summary JSON: ${SUMMARY_FILE}"
echo "Summary Markdown: ${MARKDOWN_FILE}"
