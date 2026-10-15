#!/bin/bash
set -euo pipefail

ROOT_DIR="${1:-/data2/liq-k1-state-tax-capture-r2-20261015T221939Z}"
INPUT_FILE="${2:-/data2/liq-g2-stageb-20261015T211921Z/out/M3/k1_state_request_list.json}"

mkdir -p "${ROOT_DIR}"
cd "${ROOT_DIR}"

LOG_STDOUT="${ROOT_DIR}/collector.stdout.txt"
LOG_STDERR="${ROOT_DIR}/collector.stderr.txt"
LOG_EXIT="${ROOT_DIR}/collector.exit.txt"

echo "=== Starting Collector at $(date -u +%Y-%m-%dT%H:%M:%SZ) ===" | tee -a "${LOG_STDOUT}"

# Limit memory to 4GiB (4194304 KB) and nice 10
ulimit -v 4194304 || true

EXIT_CODE=0
nice -n 10 python3 "${ROOT_DIR}/collector.py" "${ROOT_DIR}" "${INPUT_FILE}" >> "${LOG_STDOUT}" 2>> "${LOG_STDERR}" || EXIT_CODE=$?

echo "${EXIT_CODE}" > "${LOG_EXIT}"
echo "=== Collector Exited with code ${EXIT_CODE} at $(date -u +%Y-%m-%dT%H:%M:%SZ) ===" | tee -a "${LOG_STDOUT}"

exit "${EXIT_CODE}"
